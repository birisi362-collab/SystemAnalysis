import unittest
from unittest.mock import Mock

from app.llm_client import LLMError
from app.models import ArchitectureModel
from app.requirement_catalog import RequirementEntry
from app.review_runner import run_review
from app.scoped_extraction import extract_groups


class ScopedReviewTests(unittest.TestCase):
    def test_exhausted_section_and_cross_check_do_not_block_other_groups(self):
        entries = [RequirementEntry(f'R-{i}', f'Record {i}.') for i in range(95)]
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

    def test_extraction_reconciles_local_ids_and_edge_endpoints(self):
        def architecture(name):
            return dict(system_name='Stations', components=[dict(id='a', name=name), dict(id='b', name='Display')],
                        connections=[dict(id='edge', source='a', target='b')])
        call = Mock(side_effect=[LLMError('TRUNCATED', 'length'), architecture('Station 1'), architecture('Station 2')])
        result = extract_groups([RequirementEntry(str(i), 'Measurement') for i in range(8)], call, lambda _: None)
        self.assertEqual(len(result.components), 3)
        self.assertEqual(len(result.connections), 2)
        self.assertEqual(len({c.id for c in result.connections}), 2)
        self.assertNotEqual(result.connections[0].source, result.connections[1].source)
        self.assertEqual(result.connections[0].target, result.connections[1].target)

    def test_incomplete_extraction_preserves_project_and_skips_unreliable_review(self):
        import tempfile
        from pathlib import Path
        from app.pipeline import run

        partial = dict(system_name='Demo', components=[dict(id='display', name='Ekran')], connections=[])
        client = Mock(scoped_review=True, calls=[])
        client.settings.return_value = {'model': 'fixture'}
        client.extract_json.side_effect = [partial, LLMError('REASONING_EXHAUSTED', 'limit')]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.txt'
            source.write_text('\n'.join(f'G-{n}: İstasyon {n} sıcaklığı kaydedecektir.' for n in range(1, 12)))
            result = run(source, root/'output', client)
            self.assertEqual(result.review_status, 'partial')
            self.assertEqual(result.run_metadata['incomplete_extraction_groups'][0]['source_ids'], ['G-11'])
            self.assertEqual([component.name for component in result.architecture.components], ['Ekran'])
            self.assertTrue((root/'output'/'analysis_result.json').exists())
