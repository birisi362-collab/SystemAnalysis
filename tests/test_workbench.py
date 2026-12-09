import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import zipfile
from fastapi.testclient import TestClient

from app.models import FinalModel
from app.pipeline import run
from app.llm_client import FixtureClient
from app.review_store import ReviewStore, ConflictError, enrich_issues
from app.workbench import create_app

ROOT = Path(__file__).resolve().parents[1]
NEMOTRON = ROOT/'outputs/20260930_182611_214350'


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root/'source'
        run(str(ROOT/'evaluation/cases/dev_01.txt'), str(self.source), FixtureClient(ROOT/'evaluation/cases/dev_01.fixture.json'))
        self.before = (self.source/'analysis_result.json').read_bytes()
        self.store = ReviewStore(self.root/'reviews.sqlite3')
        self.p = self.store.import_run(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def apply(self, action, key='', value=None, reason='Mühendislik test gerekçesi'):
        self.p = self.store.mutate(self.p['id'], dict(version=self.p['version'], action=action, id=key, value=value or {}, actor='Test mühendisi', reason=reason))
        return self.p

    def test_edit_persists_restart_and_preserves_original_bytes(self):
        component = copy.deepcopy(self.p['state']['architecture']['components'][0])
        component['name'] = 'Düzeltilmiş bileşen'
        self.apply('upsert_component', component['id'], component)
        reopened = ReviewStore(self.root/'reviews.sqlite3').get(self.p['id'])
        self.assertEqual(reopened['state']['architecture']['components'][0]['name'], component['name'])
        self.assertNotEqual(reopened['original']['architecture']['components'][0]['name'], component['name'])
        self.assertEqual(self.before, (self.source/'analysis_result.json').read_bytes())
        self.assertEqual(self.store.import_run(self.source)['id'], self.p['id'])

    def test_undo_redo_restore_full_snapshot_and_keep_history(self):
        initial = copy.deepcopy(self.p['state'])
        c = copy.deepcopy(initial['architecture']['components'][0]); c['name'] = 'Changed'
        self.apply('upsert_component', c['id'], c)
        changed = copy.deepcopy(self.p['state'])
        self.apply('undo'); self.assertEqual(self.p['state'], initial)
        self.assertTrue(self.p['can_redo'])
        self.apply('redo'); self.assertEqual(self.p['state'], changed)
        self.assertEqual(len(self.p['history']), 4)
        self.apply('undo')
        self.apply('set_decision', 'component:'+c['id'], {'status':'approved'})
        self.assertFalse(self.p['can_redo'])
        self.assertEqual(len(self.p['history']), 6)

    def test_stale_version_rejected_without_lost_update(self):
        c = self.p['state']['architecture']['components'][0]
        self.apply('set_decision', 'component:'+c['id'], {'status':'approved'})
        with self.assertRaises(ConflictError):
            self.store.mutate(self.p['id'], dict(version=0, action='set_decision', id='component:'+c['id'], value={'status':'rejected'}, actor='Other', reason='Stale'))
        self.assertEqual(self.store.get(self.p['id'])['state']['decisions']['component:'+c['id']]['status'], 'approved')

    def test_changed_evidence_invalidates_source_and_object_approval(self):
        c = copy.deepcopy(self.p['state']['architecture']['components'][0]); rid=c['evidence'][0]['requirement_id']
        self.apply('set_decision', 'component:'+c['id'], {'status':'approved'})
        self.apply('set_decision', 'source:'+rid, {'status':'approved'})
        c['description'] = 'Yeni açıklama'
        self.apply('upsert_component', c['id'], c)
        self.assertTrue(self.p['state']['decisions']['component:'+c['id']]['stale'])
        self.assertTrue(self.p['state']['decisions']['source:'+rid]['stale'])

    def test_layout_does_not_invalidate_engineering_approval(self):
        c = self.p['state']['architecture']['components'][0]
        self.apply('set_decision', 'component:'+c['id'], {'status':'approved'})
        self.apply('layout', value={c['id']:{'x':54,'y':120}})
        self.assertFalse(self.p['state']['decisions']['component:'+c['id']]['stale'])
        self.assertEqual(self.p['state']['positions'][c['id']]['x'], 54)

    def test_bad_quote_rejected_without_partial_save(self):
        c=copy.deepcopy(self.p['state']['architecture']['components'][0]);c['evidence'][0]['quote']='Alakasız alıntı'
        with self.assertRaisesRegex(ValueError,'Alıntı'):
            self.apply('upsert_component',c['id'],c)
        self.assertEqual(self.store.get(self.p['id'])['version'],0)

    def test_engineering_addition_without_evidence_is_visible(self):
        self.apply('upsert_component', value=dict(id='manual',name='Yeni tasarım',category='component',description='',evidence=[]))
        self.assertEqual(self.p['state']['provenance']['component:manual']['origin'],'engineer_added')
        self.assertEqual(self.p['issues'],[])
        self.assertEqual(self.p['topics'],[])
        self.assertNotIn('component:manual',self.p['state']['decisions'])

    def test_invalid_endpoint_rejected(self):
        edge=copy.deepcopy(self.p['state']['architecture']['connections'][0]);edge['target']='ghost'
        with self.assertRaises(ValueError):self.apply('upsert_connection',edge['id'],edge)

    def test_delete_connected_component_requires_explicit_cascade_and_undo(self):
        edge=self.p['state']['architecture']['connections'][0]
        with self.assertRaises(ValueError):self.apply('delete_component',edge['source'])
        initial=copy.deepcopy(self.p['state'])
        self.apply('delete_component',edge['source'],{'cascade':True})
        self.assertFalse(any(e['source']==edge['source'] or e['target']==edge['source'] for e in self.p['state']['architecture']['connections']))
        self.assertTrue(all(edge['source'] not in c['related_component_ids'] for c in self.p['state']['architecture']['requirement_coverage']))
        self.apply('undo');self.assertEqual(self.p['state'],initial)

    def test_protocol_edit_does_not_create_automatic_task(self):
        edge=copy.deepcopy(self.p['state']['architecture']['connections'][0]);edge['protocol'] += ' / UDP'
        self.apply('upsert_connection',edge['id'],edge)
        self.assertEqual(self.p['issues'],[])
        self.assertEqual(self.p['state']['architecture']['connections'][0]['protocol'],edge['protocol'])

    def test_merge_cycle_rejected_and_unrelated_edit_keeps_findings_current(self):
        for fid in ['f_a','f_b']:
            self.apply('add_finding',value=dict(id=fid,severity='medium',type='other',title='Test',description='Test',evidence=[],related_component_ids=[],related_connection_ids=[]))
        self.apply('set_decision','finding:f_a',{'status':'merged','merged_into':'f_b'})
        with self.assertRaises(ValueError):self.apply('set_decision','finding:f_b',{'status':'merged','merged_into':'f_a'})
        c=copy.deepcopy(self.p['state']['architecture']['components'][0]);c['name']='Değişti'
        self.apply('upsert_component',c['id'],c)
        self.assertFalse(self.p['state']['decisions']['finding:f_a']['stale'])

    def test_coverage_edit_is_independent_of_human_approval(self):
        c=copy.deepcopy(self.p['state']['architecture']['requirement_coverage'][0]);c['status']='partially_covered'
        self.apply('set_coverage',value=c)
        self.assertEqual(self.p['issues'],[])
        self.assertNotIn('source:'+c['requirement_id'],self.p['state']['decisions'])

    def test_decisions_require_reason_but_routine_edits_do_not(self):
        self.apply('layout',value={},reason=' ')
        c=self.p['state']['architecture']['components'][0]
        with self.assertRaises(ValueError):self.apply('set_decision','component:'+c['id'],{'status':'approved'},reason=' ')
        with self.assertRaises(ValueError):
            self.store.mutate(self.p['id'],dict(version=self.p['version'],action='layout',value={},actor='',reason=''))

    def test_finding_can_be_repaired_after_related_component_removed(self):
        component=self.p['state']['architecture']['components'][0]
        finding=dict(id='f_repair',severity='medium',type='other',title='Review',description='Review',evidence=component['evidence'],related_component_ids=[component['id']],related_connection_ids=[])
        self.apply('add_finding',value=finding)
        self.apply('set_decision','finding:f_repair',{'status':'accepted'})
        self.apply('delete_component',component['id'],{'cascade':True})
        self.assertEqual(self.p['issues'],[])
        self.assertEqual(self.p['topics'][0]['status'],'reopened')
        finding['related_component_ids']=[]
        finding['title']='Updated review'
        self.apply('edit_finding','f_repair',finding)
        self.assertFalse(any(i['code']=='UNKNOWN_COMPONENT_REF' for i in self.p['issues']))
        self.assertEqual(self.p['topics'][0]['status'],'reopened')
        self.assertEqual(self.p['state']['analysis']['findings'][0]['title'],'Updated review')
        self.apply('undo')
        self.assertEqual(self.p['state']['analysis']['findings'][0]['related_component_ids'],[component['id']])

    def test_finding_missing_evidence_points_to_editable_finding(self):
        self.apply('add_finding',value=dict(id='f_note',severity='low',type='other',title='Observation',description='Observation',evidence=[]))
        self.assertEqual(self.p['issues'],[])
        self.assertEqual(self.p['topics'][0]['finding_id'],'f_note')
        changed=copy.deepcopy(self.p['state']['analysis']['findings'][0]);changed['id']='wrong'
        with self.assertRaises(ValueError):self.apply('edit_finding','f_note',changed)

    @unittest.skipUnless(NEMOTRON.exists(),'Recorded Nemotron run is not in this checkout')
    def test_nemotron_endpoint_context_is_distinguished_from_direct_evidence(self):
        final=FinalModel.model_validate_json((NEMOTRON/'analysis_result.json').read_bytes())
        issues=enrich_issues(final)
        mismatches=[i for i in issues if i['code']=='COVERAGE_EVIDENCE_MISMATCH']
        self.assertEqual(len(mismatches),4)
        self.assertEqual(len(issues),5)
        self.assertTrue(any(i['code']=='COVERAGE_WITHOUT_LINKS' for i in issues))
        self.assertTrue(all(i['object_id'] and i['source_id'] for i in mismatches))
        self.assertEqual(len(final.validation_issues),20)  # Original run stays intact.


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/'source'
        run(str(ROOT/'evaluation/cases/dev_01.txt'),str(self.source),FixtureClient(ROOT/'evaluation/cases/dev_01.fixture.json'))
        self.app=create_app(self.root/'data')
        self.client=TestClient(self.app);self.client.__enter__()
        self.token=self.client.get('/api/bootstrap').json()['token']
        self.headers={'X-Workbench-Token':self.token}

    def tearDown(self):
        self.client.__exit__(None,None,None);self.temp.cleanup()

    def test_cross_origin_and_missing_token_rejected(self):
        body={'path':str(self.source)}
        self.assertEqual(self.client.post('/api/projects/import',json=body).status_code,403)
        self.assertEqual(self.client.post('/api/projects/import',json=body,headers={**self.headers,'Origin':'https://untrusted.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/bootstrap',headers={'Host':'untrusted.example'}).status_code,400)
        self.assertEqual(self.client.get('/api/bootstrap',headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)

    def test_import_edit_export_contains_original_and_review(self):
        p=self.client.post('/api/projects/import',json={'path':str(self.source)},headers=self.headers).json()
        c=copy.deepcopy(p['state']['architecture']['components'][0]);c['name']='API düzenlemesi'
        response=self.client.post('/api/projects/'+p['id']+'/changes',json=dict(version=0,action='upsert_component',id=c['id'],value=c,actor='Mühendis',reason='Ad düzeltmesi'),headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        exported=self.client.get('/api/projects/'+p['id']+'/export')
        self.assertEqual(exported.status_code,200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as z:
            final=json.loads(z.read('analysis_result.json'));original=json.loads(z.read('original_analysis_result.json'));review=json.loads(z.read('engineering_review.json'))
            self.assertEqual(final['architecture']['components'][0]['name'],'API düzenlemesi')
            self.assertNotEqual(final['architecture'],original['architecture'])
            self.assertEqual(len(review['history']),2)
            self.assertIn('system_diagram.mmd',z.namelist())

    def test_invalid_import_returns_readable_error(self):
        response=self.client.post('/api/projects/import',json={'path':str(self.root/'missing')},headers=self.headers)
        self.assertEqual(response.status_code,422)
        self.assertIn('Dosya',response.json()['detail'])

    def test_api_conflict_is_409(self):
        p=self.client.post('/api/projects/import',json={'path':str(self.source)},headers=self.headers).json()
        c=p['state']['architecture']['components'][0]
        cmd=dict(version=0,action='set_decision',id='component:'+c['id'],value={'status':'approved'},actor='Mühendis',reason='İncelendi')
        self.assertEqual(self.client.post('/api/projects/'+p['id']+'/changes',json=cmd,headers=self.headers).status_code,200)
        self.assertEqual(self.client.post('/api/projects/'+p['id']+'/changes',json=cmd,headers=self.headers).status_code,409)

    def start_analysis(self, **body):
        return self.client.post('/api/analysis', json=body, headers=self.headers)

    def await_analysis(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()
        for _ in range(100):
            if job['status'] not in ('queued', 'running'):
                return job
            time.sleep(.02)
            job = self.client.get('/api/jobs/' + job['id']).json()
        self.fail('Job did not finish')

    def test_first_diagram_uses_latest_approved_plan_and_option_leaves_tid_unchanged(self):
        tid = self.root/'inventory.txt'
        quote = 'Stok kaydı Depo Uygulaması ve Bildirim Hizmeti üzerinden izlenir.'
        tid.write_text('TID-01: ' + quote, encoding='utf-8')
        evidence = [dict(requirement_id='TID-01', quote=quote)]
        blueprint = dict(
            system_name='Envanter',
            components=[
                dict(id='inventory', name='Depo Uygulaması', evidence=evidence),
                dict(id='notice', name='Bildirim Hizmeti', evidence=evidence),
            ],
            connections=[],
        )
        question = dict(
            id='notice-policy',
            question='Depo Uygulaması doğrudan bildirim göndersin mi?',
            rationale='Bildirim aktarım yolu açık.',
            evidence=evidence,
            component_ids=['inventory', 'notice'],
            analogy='İş emri sistemleri, kayıt ile bildirimi ayrı tutabilir.',
            options=[
                dict(label='Evet', consequence='Şemada bildirim hattı eklenir.', changes=[
                    dict(action='add', kind='connection', id='notify', value=dict(
                        source='inventory', target='notice', type='data', label='Bildirim isteği',
                    )),
                ]),
                dict(label='Hayır', consequence='İki birim arasında doğrudan hat çizilmez.'),
            ],
        )
        initial = dict(summary='İki birim çizilecek.', architecture=blueprint, questions=[question])
        revised = copy.deepcopy(initial)
        revised['architecture']['components'][0]['description'] = 'Stok takibi'
        revised['architecture']['connections'].append(
            dict(id='status', source='notice', target='inventory', label='Bildirim durumu', evidence=[])
        )
        incomplete = copy.deepcopy(initial)
        for unit in incomplete['architecture']['components']:
            unit['evidence'] = []
        model = Mock(calls=[])
        model.settings.return_value = {}
        model.extract_json.side_effect = [initial, incomplete, revised]

        with patch('app.workbench.LLMClient', return_value=model):
            planned = self.await_analysis(self.start_analysis(input_path=str(tid), two_pass=False, plan_first=True))
            self.assertEqual(planned['status'], 'plan_ready', planned)
            self.assertEqual(self.client.get('/api/bootstrap').json()['projects'], [])
            self.assertEqual(planned['design_plan']['plan']['questions'][0]['evidence'], evidence)
            discarded = self.await_analysis(self.start_analysis(
                plan_job_id=planned['id'], plan_first=True, plan_feedback='Adları kısalt.',
            ))
            self.assertEqual(discarded['status'], 'failed', discarded)
            self.assertIn('Önceki planı açıp', discarded['message'])
            updated = self.await_analysis(self.start_analysis(
                plan_job_id=planned['id'], plan_first=True, plan_feedback='Stok takibini açıkça yaz.',
            ))
            self.assertEqual(updated['status'], 'plan_ready', updated)
            self.assertEqual(self.start_analysis(plan_job_id=planned['id']).status_code, 409)
            self.assertEqual(self.client.get('/api/bootstrap').json()['projects'], [])
            self.assertIn('Stok takibini açıkça yaz.', model.extract_json.call_args.args[1])
            approved = self.await_analysis(self.start_analysis(plan_job_id=updated['id']))
            self.assertEqual(approved['status'], 'completed', approved)
            self.assertEqual(model.extract_json.call_count, 3)
        project_url = '/api/projects/' + approved['project_id']
        project = self.client.get(project_url).json()
        architecture = project['state']['architecture']
        self.assertEqual(architecture, updated['design_plan']['plan']['architecture'])
        self.assertEqual(architecture['connections'][0]['evidence'], [])
        topic = project['topics'][0]
        self.assertEqual(topic['status'], 'open')
        self.assertEqual(topic['primary_object_ids'], ['inventory', 'notice'])
        changed = self.client.post(project_url + '/changes', headers=self.headers, json=dict(
            version=project['version'], action='choose_design_option', id=topic['id'],
            actor='Mühendis', value=dict(question_index=0, option_index=0),
        ))
        self.assertEqual(changed.status_code, 200, changed.text)
        saved = changed.json()
        self.assertEqual({edge['id'] for edge in saved['state']['architecture']['connections']},
                         {'status', 'notify'})
        self.assertEqual(saved['state']['source_catalog'], project['state']['source_catalog'])
        self.assertEqual(saved['topics'][0]['status'], 'completed')
        self.assertEqual(saved['topics'][0]['decision']['note'], 'Evet')
        undone = self.client.post(project_url + '/changes', headers=self.headers, json=dict(
            version=saved['version'], action='undo', actor='Mühendis',
        ))
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(undone.json()['state']['architecture'], architecture)
        self.assertEqual(undone.json()['topics'][0]['status'], 'open')

    def test_plan_preserves_verified_architecture_when_part_of_model_output_is_wrong(self):
        tid = self.root/'inventory.txt'
        quote = 'Depo uygulaması bildirim hizmetine stok güncellemesi gönderir.'
        tid.write_text('TID-01: ' + quote, encoding='utf-8')
        citation = dict(requirement_id='TID-01', quote=quote)
        alias = dict(requirement_id='TID-99', quote=quote)
        invalid = dict(requirement_id='TID-01', quote='Kaynakta bulunmayan alıntı')
        architecture = dict(system_name='Envanter', components=[
            dict(id='depot', name='Depo', evidence=[citation, invalid]),
            dict(id='notifications', name='Bildirim hizmeti', evidence=[alias]),
            dict(id='unknown', name='Ek sistem', evidence=[invalid]),
        ], connections=[
            dict(id='stock-update', source='depot', target='notifications', evidence=[citation], protocol='Ethernet'),
            dict(id='extra', source='depot', target='unknown', evidence=[citation]),
        ])
        question = dict(id='update-interval', question='Bildirim zamanını belirleyelim mi?',
                        rationale='TİD zaman aralığını tanımlamıyor.', evidence=[alias, invalid],
                        component_ids=['depot', 'unknown'], connection_ids=['stock-update', 'extra'],
                        options=[
                            dict(label='İlk şemayı koru', consequence='Mevcut çizim korunur.'),
                            dict(label='Ek sisteme ilet', consequence='Yeni hat açılır.', changes=[
                                dict(action='add', kind='connection', id='routed',
                                     value=dict(source='depot', target='unknown')),
                            ]),
                        ])
        model = Mock(calls=[])
        model.settings.return_value = {}
        model.extract_json.return_value = dict(summary='Envanter', architecture=architecture,
                                               questions=[question, {**question, 'id': 'bad', 'evidence': [invalid]}])
        with patch('app.workbench.LLMClient', return_value=model):
            job = self.await_analysis(self.start_analysis(input_path=str(tid), two_pass=False, plan_first=True))
            self.assertEqual(job['status'], 'plan_ready', job)
            design = job['design_plan']
            checked = design['plan']['architecture']
            self.assertEqual([unit['id'] for unit in checked['components']], ['depot', 'notifications'])
            self.assertEqual([unit['evidence'] for unit in checked['components']], [[citation], [citation]])
            self.assertEqual([edge['id'] for edge in checked['connections']], ['stock-update'])
            self.assertIsNone(checked['connections'][0]['protocol'])
            result = design['plan']['questions']
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]['evidence'], [citation])
            self.assertEqual(result[0]['component_ids'], ['depot'])
            self.assertEqual(result[0]['connection_ids'], ['stock-update'])
            self.assertEqual([option['label'] for option in result[0]['options']], ['İlk şemayı koru'])
            self.assertTrue(any('Ek sistem' in note for note in design['validation_notes']))
            self.assertTrue(any('protokolü' in note for note in design['validation_notes']))
            self.assertTrue(any('seçeneği' in note for note in design['validation_notes']))
            self.assertEqual(self.client.get('/api/bootstrap').json()['projects'], [])
            drawn = self.await_analysis(self.start_analysis(plan_job_id=job['id']))
        self.assertEqual(drawn['status'], 'completed', drawn)
        self.assertEqual(model.extract_json.call_count, 1)
        project = self.client.get('/api/projects/' + drawn['project_id']).json()
        self.assertEqual(project['state']['architecture'], checked)
        self.assertEqual(project['original']['run_metadata']['approved_design_plan']['validation_notes'],
                         design['validation_notes'])

    def test_plan_without_a_verified_unit_can_be_revised_but_cannot_be_drawn(self):
        tid = self.root/'inventory.txt'
        quote = 'Depo uygulaması stok kaydını izler.'
        tid.write_text(f'TID-01: {quote}\nTID-02: {quote}', encoding='utf-8')
        initial = dict(summary='Envanter', architecture=dict(system_name='Envanter', components=[
            dict(id='depot', name='Depo', evidence=[dict(requirement_id='TID-99', quote=quote)]),
        ], connections=[]))
        revised = copy.deepcopy(initial)
        revised['architecture']['components'][0]['evidence'][0]['requirement_id'] = 'TID-01'
        model = Mock(calls=[])
        model.settings.return_value = {}
        model.extract_json.side_effect = [initial, revised]
        with patch('app.workbench.LLMClient', return_value=model):
            job = self.await_analysis(self.start_analysis(input_path=str(tid), plan_first=True, two_pass=False))
            self.assertEqual(job['status'], 'plan_ready', job)
            self.assertEqual(job['design_plan']['plan']['architecture']['components'], [])
            self.assertIn('düzeltme', job['message'])
            rejected = self.start_analysis(plan_job_id=job['id'])
            self.assertEqual(rejected.status_code, 422)
            self.assertIn('en az bir birim', rejected.json()['detail'])
            self.assertEqual(model.extract_json.call_count, 1)
            self.assertEqual(self.client.get('/api/bootstrap').json()['projects'], [])
            updated = self.await_analysis(self.start_analysis(
                plan_job_id=job['id'], plan_first=True, plan_feedback='Depo birimi için TID-01 maddesini kullan.',
            ))
            self.assertEqual(updated['status'], 'plan_ready', updated)
            self.assertEqual(updated['design_plan']['plan']['architecture']['components'][0]['id'], 'depot')
            drawn = self.await_analysis(self.start_analysis(plan_job_id=updated['id']))
            self.assertEqual(drawn['status'], 'completed', drawn)
            self.assertEqual(model.extract_json.call_count, 2)

    def test_finding_closure_and_export_keep_reason_without_automatic_tasks(self):
        p=self.client.post('/api/projects/import',json={'path':str(self.source)},headers=self.headers).json()
        endpoint='/api/projects/'+p['id']+'/changes'
        p=self.client.post(endpoint,json=dict(version=p['version'],action='upsert_component',value=dict(id='manual',name='Yeni tasarım',category='system',evidence=[]),actor='Mühendis',reason='Mühendislik ilavesi'),headers=self.headers).json()
        self.assertEqual(p['topics'],[])
        p=self.client.post(endpoint,json=dict(version=p['version'],action='add_finding',value=dict(id='note',title='Tasarım kararı',description='Belge dışı ilaveyi değerlendirelim.',severity='low',type='other',related_component_ids=['manual'],evidence=[]),actor='Mühendis'),headers=self.headers).json()
        topic=next(t for t in p['topics'] if t['object_ids']==['manual'])
        response=self.client.post(endpoint,json=dict(version=p['version'],action='set_topic_decision',id=topic['id'],value={'status':'accepted'},actor='Mühendis',reason='Belge dışı tasarım kararını gerekçesiyle kabul ettim'),headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        exported=self.client.get('/api/projects/'+p['id']+'/export')
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            review=json.loads(archive.read('engineering_review.json'))
            t=next(t for t in review['topics'] if t['id']==topic['id'])
            self.assertEqual(t['status'],'completed')
            self.assertIn('Belge dışı',t['decision']['note'])
            self.assertEqual(review['issues'],[])


if __name__=='__main__':unittest.main()
