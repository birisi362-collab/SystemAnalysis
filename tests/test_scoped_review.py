import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from app.llm_client import LLMError
from app.models import ArchitectureModel
from app.requirement_catalog import RequirementEntry
from app.review_runner import run_review
from app.scoped_extraction import extract_groups
from app.pipeline import run


class ScopedReviewTests(unittest.TestCase):
    def test_exhausted_section_and_cross_check_do_not_block_other_groups(self):
        entries = [RequirementEntry(f'R-{i}', f'Record {i}. ' + 'Additional context. ' * 9) for i in range(95)]
        architecture = ArchitectureModel.model_validate(dict(system_name='Stations',
            components=[dict(id='a', name='Recorder'), dict(id='b', name='Display')],
            connections=[dict(id='ab', source='a', target='b', evidence=[
                dict(requirement_id='R-1'), dict(requirement_id='R-91')])]))
        client = Mock(calls=[])
        def answer(system, prompt):
            if '[R-0]' in prompt:
                raise LLMError('REASONING_EXHAUSTED', 'limit')
            return {'findings': []}
        client.extract_json.side_effect = answer
        report = run_review(client, entries, architecture, lambda _: None, lambda *_: None, scoped=True)
        self.assertGreater(report['calls'], 8)
        self.assertEqual(len(report['retry_tasks']), 1)
        self.assertLess(len(report['retry_tasks'][0]['entries']), 10)
        self.assertTrue(any(s['status'] == 'completed' and s['source_ids'] == ['R-1', 'R-91'] for s in report['sections']))
        self.assertTrue(any('R-94' in s['source_ids'] and s['status'] == 'completed' for s in report['sections']))

    def test_extraction_shrinks_future_groups_and_merges_shared_names(self):
        entries = [RequirementEntry(f'G-{n}', f'Sayaç {n}, Ekran birimine RS-422 üzerinden ölçüm gönderir.')
                   for n in range(7)]
        sizes = []

        def response(system, prompt):
            self.assertIn('Write any assumptions in Turkish', system)
            rows = json.loads(prompt.splitlines()[0].removeprefix('Source records: '))
            sizes.append(len(rows))
            if len(rows) == 3:
                raise LLMError('TRUNCATED', 'length')
            row = rows[0]
            rid, quote = row['id'], row['text']
            return dict(system_name='Ölçüm',
                        components=[dict(id='meter', name=quote.split(',')[0], evidence=[dict(requirement_id=rid, quote=quote)]),
                                    dict(id='screen_'+rid, name='Ekran', evidence=[dict(requirement_id=rid, quote=quote)])],
                        connections=[dict(id='edge', source='meter', target='screen_'+rid,
                                          protocol='RS-422', evidence=[dict(requirement_id=rid, quote=quote)])])

        result = extract_groups(entries, response, lambda _: None)
        self.assertEqual(sizes, [3, 2, 1, 2, 1, 1])
        self.assertEqual(len(result.components), 6)
        self.assertEqual(len(result.connections), 5)
        self.assertEqual(len({c.id for c in result.connections}), 5)
        self.assertEqual(len({e.target for e in result.connections}), 1)

    def test_extraction_drops_bad_sources_and_unverified_protocol(self):
        source = RequirementEntry('G-1', 'Sayaç, Ekrana ölçüm gönderir.')
        valid = dict(requirement_id=source.requirement_id, quote=source.text)
        invalid = dict(requirement_id=source.requirement_id, quote='Bu alıntı uyduruldu.')
        reply = dict(system_name='Ölçüm', components=[
            dict(id='meter', name='Sayaç', evidence=[valid]),
            dict(id='screen', name='Ekran', evidence=[valid]),
            dict(id='unsupported', name='Ayrı sunucu', evidence=[invalid])],
            connections=[
                dict(id='supported', source='meter', target='screen', protocol='UDP', evidence=[valid]),
                dict(id='unsupported-edge', source='meter', target='unsupported', evidence=[valid])])
        notes = []
        arch = extract_groups([source], Mock(return_value=reply), lambda _: None, quality_notes=notes)
        self.assertEqual([c.id for c in arch.components], ['meter', 'screen'])
        self.assertEqual([e.id for e in arch.connections], ['supported'])
        self.assertIsNone(arch.connections[0].protocol)
        self.assertEqual(notes[0]['codes'], ['EXTRACTION_ENDPOINT', 'EXTRACTION_EVIDENCE', 'EXTRACTION_PROTOCOL'])

    def test_prohibited_protocol_does_not_become_an_active_protocol(self):
        entry = RequirementEntry('TID-031', 'A sends measurements to B. Bu arayüzde MQTT kullanılmaz.')
        notes = ('UNIT | a | A | component | TID-031 | A sends\n'
                 'UNIT | b | B | external | TID-031 | to B\n'
                 f'FLOW | f | a | b | unidirectional | data | MQTT | ölçüm | TID-031 | {entry.text}')
        warnings = []
        result = extract_groups([entry], Mock(return_value={'answer': notes}), lambda _: None,
                                quality_notes=warnings, staged=True, adaptive=True)
        self.assertIsNone(result.connections[0].protocol)
        self.assertIn('EXTRACTION_PROTOCOL', warnings[0]['codes'])

    def test_real_world_note_variants_keep_directed_flows_without_format_calls(self):
        entry = RequirementEntry('TID-025', 'Tarife servisi fiyatları HTTPS ile sayaca gönderir.')
        notes = ('UNIT | t | Tarife servisi | external service | TID-025 | "Tarife servisi"\n'
                 'UNIT | m | Sayaç | meter | TID-025 | sayaca\n'
                 'FLOW | f | t | m | sender-to-receiver | notification | HTTPS | Fiyat | TID-025 | '
                 '"Tarife servisi fiyatları HTTPS ile sayaca gönderir."')
        call = Mock(return_value={'answer': notes})
        result = extract_groups([entry], call, lambda _: None, staged=True, adaptive=True)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(result.components[0].category, 'external')
        edge, = result.connections
        self.assertEqual((edge.source, edge.target, edge.protocol), ('t', 'm', 'HTTPS'))

    def test_partial_records_survive_and_are_replaced_after_resume(self):
        entry = RequirementEntry('TID-003', 'A sends a pulse to B.')
        notes = ('UNIT | a | A | meter | TID-003 | A sends\n'
                 'UNIT | b | B | collector | TID-003 | to B\n'
                 'FLOW | f | a | b | unidirectional | pulse | - | pulse | TID-003 | a pulse')
        call = Mock(side_effect=[{'answer': notes + '\nFLOW | malformed'}, {}])
        checkpoint = {}
        incomplete = []
        part = extract_groups([entry], call, lambda _: None, incomplete, staged=True, adaptive=True,
                              save_state=lambda state: checkpoint.update(json.loads(json.dumps(state))))
        self.assertEqual([e.label for e in part.connections], ['pulse'])
        self.assertEqual(incomplete[0]['error_code'], 'EXTRACTION_PARTIAL')
        fixed = Mock(return_value={'answer': notes.replace('| pulse | TID-003', '| repaired pulse | TID-003')})
        complete = extract_groups([entry], fixed, lambda _: None, [], staged=True, adaptive=True,
                                  resume=checkpoint)
        self.assertEqual([e.label for e in complete.connections], ['repaired pulse'])
        self.assertEqual(fixed.call_count, 1)

    def test_deadline_preserves_valid_architecture_and_pending_sources(self):
        quote = 'İstasyon 1 sıcaklığı kaydedecektir.'
        partial = dict(system_name='Demo', components=[dict(id='reader', name='İstasyon 1',
                       evidence=[dict(requirement_id='G-1', quote=quote)])], connections=[])
        client = Mock(scoped_review=True, calls=[])
        client.settings.return_value = {'model': 'fixture'}
        client.extract_json.side_effect = [partial, LLMError('TIME_BUDGET', 'deadline')]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.txt'
            source.write_text('\n'.join(f'G-{n}: İstasyon {n} sıcaklığı kaydedecektir.' for n in range(1, 9)), encoding='utf-8')
            result = run(source, root/'output', client)
            self.assertEqual(result.review_status, 'partial')
            groups = result.run_metadata['incomplete_extraction_groups']
            self.assertEqual([rid for group in groups for rid in group['source_ids']],
                             ['G-4', 'G-5', 'G-6', 'G-7', 'G-8'])
            self.assertTrue(all(group['error_code'] == 'TIME_BUDGET' for group in groups))
            self.assertEqual([component.name for component in result.architecture.components], ['İstasyon 1'])
            self.assertTrue((root/'output'/'architecture_pass1.json').exists())
            self.assertTrue((root/'output'/'analysis_result.json').exists())
            self.assertEqual(client.extract_json.call_count, 2)

    def test_truncated_notes_are_split_before_formatting(self):
        entries = [RequirementEntry(f'G-{n}', f'Sayaç {n} ölçüm toplar.') for n in range(2)]
        attempts = []

        def reply(system, prompt, stage, retry=False):
            attempts.append(stage)
            if len(attempts) == 1:
                return {'answer': 'UNIT | stopped', 'partial': True}
            if stage == 'notes':
                row = json.loads(prompt.splitlines()[0].removeprefix('Source records: '))[0]
                rid = row['id']
                return {'answer': f"SYS | Ölçüm\nUNIT | {rid} | Sayaç {rid[-1]} | component | {rid} | {row['text']}"}
            rid = 'G-0' if 'G-0' in prompt else 'G-1'
            return {'system_name': 'Ölçüm', 'components': [
                {'id': rid, 'name': f'Sayaç {rid[-1]}', 'evidence': [
                    {'requirement_id': rid, 'quote': f'Sayaç {rid[-1]} ölçüm toplar.'}
                ]}], 'connections': []}

        result = extract_groups(entries, reply, lambda _: None, staged=True)
        self.assertEqual(attempts, ['notes', 'notes', 'format', 'notes', 'format'])
        self.assertEqual([c.name for c in result.components], ['Sayaç 0', 'Sayaç 1'])

    def test_adaptive_groups_keep_dense_requirements_and_sections_separate(self):
        from app.scoped_extraction import planned_groups

        entries = [
            RequirementEntry('A1', 'Kısa kayıt.', section='A'),
            RequirementEntry('A2', 'Kısa kayıt.', section='A'),
            RequirementEntry('A3', 'Uzun kayıt. ' * 55, section='A'),
            RequirementEntry('B1', 'Kısa kayıt.', section='B'),
            RequirementEntry('B2', 'Kısa kayıt.', section='B'),
            RequirementEntry('C1', 'Kısa kayıt.', section='C'),
        ]
        groups = planned_groups(entries, adaptive=True)
        self.assertEqual([[item.requirement_id for item in group] for group in groups],
                         [['A1', 'A2'], ['A3'], ['B1', 'B2'], ['C1']])

    def test_resume_reuses_notes_when_formatter_was_interrupted(self):
        entry = RequirementEntry('G-1', 'Sayaç ölçümü kaydeder.')
        checkpoint = {}
        stages = []

        def record(state):
            checkpoint.clear()
            checkpoint.update(json.loads(json.dumps(state)))

        def interrupted(system, prompt, *, stage, retry=False):
            stages.append(stage)
            if stage == 'notes':
                return {'answer': f'SYS | Ölçüm\nUNIT | a | Sayaç | component | G-1 | {entry.text}'}
            raise LLMError('TIMEOUT', 'formatter interrupted')

        with self.assertRaises(LLMError):
            extract_groups([entry], interrupted, lambda _: None, [], staged=True, save_state=record)

        def completed(system, prompt, *, stage, retry=False):
            stages.append(stage)
            self.assertEqual(stage, 'format')
            return dict(system_name='Ölçüm', components=[
                dict(id='a', name='Sayaç', evidence=[dict(requirement_id='G-1', quote=entry.text)])
            ], connections=[])

        result = extract_groups([entry], completed, lambda _: None, [], staged=True,
                                resume=checkpoint, save_state=record)
        self.assertEqual(stages, ['notes', 'format', 'format'])
        self.assertEqual(result.components[0].name, 'Sayaç')
        self.assertFalse(checkpoint['pending'])
