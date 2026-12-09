from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from pydantic import ValidationError
from .document_reader import read_blocks
from .requirement_catalog import build_catalog_blocks
from .llm_client import LLMError, prompt_hash
from .models import AnalysisResult, ArchitectureModel, FinalModel
from .prompts import EXTRACTION_SYSTEM_PROMPT, extraction_user_prompt
from .renderer import write_outputs
from .review_runner import run_review, check_proposed_changes

PROMPT_VERSION='v7.2'
EXTRACTION_CHECKPOINT = 'extraction_checkpoint.json'


def read_extraction_checkpoint(path):
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or payload.get('version') != 1 or not isinstance(payload.get('pending'), list):
        raise ValueError('Mimari çıkarım kaydı bu sürümde okunamıyor.')
    return payload

def run(input_path,output_dir,llm,two_pass=True,progress=None,max_input_chars=None, resume_from=None, approved_plan=None):
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()): raise ValueError('Output directory must be empty. Use a new run directory to avoid mixing results.')
    start=time.monotonic();exchanges=[]
    metadata={'app_version':'7.0','prompt_version':PROMPT_VERSION,
              'started_at':datetime.now(timezone.utc).isoformat(), 'settings':llm.settings(),
              'input_name':Path(input_path).name,'input_sha256':hashlib.sha256(Path(input_path).read_bytes()).hexdigest(),
              'two_pass':two_pass,'run_status':'running'}
    def save():
        metadata['elapsed_seconds']=round(time.monotonic()-start,3)
        (out/'run_record.json').write_text(json.dumps({'metadata':metadata,'exchanges':exchanges,'transport_calls':llm.calls},ensure_ascii=False,indent=2),encoding='utf-8')
    def note(s):
        if progress: progress(s)
    def call(system,user, *, stage=None, retry=False, token_limit=None):
        record={'prompt_hash':prompt_hash(system,user),'system_prompt':system,'user_prompt':user}
        exchanges.append(record)
        try:
            if stage:
                record['extraction_stage'] = stage
                if token_limit is None:
                    result = llm.extract_stage(system, user, stage=stage, retry=retry)
                else:
                    result = llm.extract_stage(system, user, stage=stage, retry=retry, token_limit=token_limit)
            else:
                result = llm.extract_json(system, user)
            record['parsed'] = result
            return result
        except Exception as exc:
            record['error_code']=getattr(exc,'code',type(exc).__name__);raise
        finally: save()
    try:
        note('Doküman okunuyor; kaynak konumları korunuyor.')
        entries=build_catalog_blocks(read_blocks(input_path))
        if not entries: raise LLMError('EMPTY_DOCUMENT','Belgede okunabilir metin bulunamadı. Metin içeren bir TXT, DOCX veya PDF seçin.')
        catalog=[asdict(e) for e in entries]
        (out/'source_catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2),encoding='utf-8')
        metadata['catalog_sha256']=hashlib.sha256(json.dumps(catalog,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        user=extraction_user_prompt(entries)
        if max_input_chars is not None and len(user)>max_input_chars: raise LLMError('INPUT_BUDGET','Document exceeds the configured character budget. The source was not truncated.')
        note('Onaylanan plan çiziliyor.' if approved_plan is not None
             else f'{len(entries)} kaynak kaydı. Mimari çıkarılıyor...')
        incomplete_groups = []
        def save_architecture(architecture):
            path = out/'architecture_pass1.json'
            staged = path.with_suffix('.tmp')
            staged.write_text(architecture.model_dump_json(indent=2), encoding='utf-8')
            staged.replace(path)
        scoped = getattr(llm, 'scoped_extraction', None)
        if not isinstance(scoped, bool):
            scoped = getattr(llm, 'scoped_review', False) is True
        adaptive = getattr(llm, 'adaptive_extraction', False) is True
        whole_limit = getattr(llm, 'whole_document_chars', 0)
        use_whole = (adaptive and scoped and not resume_from and type(whole_limit) is int
                     and 0 < sum(len(entry.text) for entry in entries) <= whole_limit)
        arch = None
        if approved_plan is not None:
            from .design_plan import DesignPlan
            if approved_plan['catalog_sha256'] != metadata['catalog_sha256']:
                raise LLMError('PLAN_SOURCE_CHANGED', 'TİD değişti. Yeni bir çizim planı hazırlayın.')
            approved = DesignPlan.model_validate(approved_plan['plan'])
            arch = approved.architecture
            metadata['extraction_prompt_version'] = 'approved-design-plan'
            metadata['approved_design_plan'] = {
                **approved.model_dump(exclude={'architecture'}),
                'validation_notes': approved_plan.get('validation_notes', []),
            }
        elif use_whole:
            from .scoped_extraction import SPLIT_ERRORS, grounded_fragment
            note('İlk mimari, tüm kaynaklar birlikte değerlendirilerek çıkarılıyor.')
            metadata['extraction_prompt_version'] = 'whole-document'
            try:
                candidate = ArchitectureModel.model_validate(call(EXTRACTION_SYSTEM_PROMPT, user))
                checked, warnings = grounded_fragment(candidate, entries)
                if (not checked.components or len(checked.components) != len(candidate.components)
                        or len(checked.connections) != len(candidate.connections)):
                    raise LLMError('EXTRACTION_EVIDENCE', 'Tüm belge çıktısında eksik kaynak veya bağlantı ucu var.')
                arch = checked
                if warnings:
                    metadata['extraction_quality_notes'] = [dict(source_ids=[e.requirement_id for e in entries],
                                                                  codes=warnings)]
            except (ValidationError, LLMError) as exc:
                code = getattr(exc, 'code', 'SCHEMA')
                if code not in SPLIT_ERRORS | {'GATEWAY_TIMEOUT', 'TIMEOUT', 'CONTEXT_LIMIT'}:
                    raise
                metadata['whole_document_fallback'] = code
                note('Tek istekte kullanılabilir mimari alınamadı. Küçük kaynak gruplarına geçiliyor.')
        if scoped and arch is None:
            from .scoped_extraction import extract_groups
            metadata['incomplete_extraction_groups'] = incomplete_groups
            snapshot = read_extraction_checkpoint(resume_from) if resume_from else None
            if snapshot and (snapshot.get('input_sha256') != metadata['input_sha256']
                             or snapshot.get('catalog_sha256') != metadata['catalog_sha256']):
                raise LLMError('RESUME_SOURCE_CHANGED', 'Kaynak belge değişti. Güncel belge için yeni analiz başlatın.')
            staged_extraction = getattr(llm, "two_stage_extraction", False) is True
            metadata['extraction_prompt_version'] = 'scoped-v5' if adaptive else ('scoped-v3' if staged_extraction else 'scoped-v2')
            metadata['extraction_quality_notes'] = snapshot.get('quality_notes', []) if snapshot else []

            def save_state(state):
                path = out/EXTRACTION_CHECKPOINT
                staged_path = path.with_suffix('.tmp')
                payload = dict(version=1, input_sha256=metadata['input_sha256'],
                               catalog_sha256=metadata['catalog_sha256'], **state)
                staged_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
                staged_path.replace(path)

            arch = extract_groups(entries, call, note, incomplete_groups, checkpoint=save_architecture,
                                  quality_notes=metadata['extraction_quality_notes'], staged=staged_extraction,
                                  adaptive=adaptive, token_ceiling=getattr(llm, 'max_tokens', None),
                                  resume=snapshot, save_state=save_state,
                                  initial_group_size=8 if 'nemotron' in str(getattr(llm, 'model', '')).lower() else 3)
        elif arch is None and not scoped:
            if resume_from:
                raise LLMError('RESUME_PROFILE', 'Devam etmek için bölümlü çıkarımı destekleyen profili kullanın.')
            arch = ArchitectureModel.model_validate(call(EXTRACTION_SYSTEM_PROMPT,user))
        analysis=AnalysisResult();review_status='skipped'
        # Preserve pass 1 even if pass 2 fails.
        save_architecture(arch)
        if incomplete_groups:
            review_status = "partial"
        elif two_pass:
            note('Mimari kaynak metne karşı inceleniyor...')
            try:
                class RecordedReviewClient:
                    @property
                    def calls(self): return llm.calls
                    def extract_json(self, system, user): return call(system, user)
                def checkpoint(report, message):
                    (out/'review_diagnostics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    note(message)
                report=run_review(RecordedReviewClient(),entries,arch,lambda changes:check_proposed_changes(arch,entries,changes),checkpoint, scoped=getattr(llm, "scoped_review", False) is True)
                checkpoint(report,'Model değerlendirmesinin kullanılabilir sonuçları korunuyor.')
                analysis=AnalysisResult.model_validate(report['analysis'])
                answered=any(s['status'] in ('completed','partial') for s in report['sections'])
                incomplete=bool(report['retry_tasks'] or report['excluded'] or any(s.get('cross_review_incomplete') or s['status']=='failed' for s in report['sections']))
                review_status=('partial' if incomplete else 'completed') if answered else 'failed'
                if review_status=='failed':
                    metadata['review_error_code']=next((s['error_code'] for s in reversed(report['sections']) if s.get('error_code')), 'SCHEMA')
                    metadata['review_error']='Review did not produce a usable result; inspect review_diagnostics.json.'
            except (LLMError,ValidationError) as exc:
                review_status='failed';metadata['review_error_code']=getattr(exc,'code','SCHEMA')
                metadata['review_error']=str(exc) if isinstance(exc,LLMError) else 'Review schema validation failed; inspect recorded response.'
        if approved_plan is not None:
            from .design_plan import plan_findings
            planned_questions = plan_findings(approved)
            occupied = {finding.id for finding in planned_questions}
            for finding in analysis.findings:
                if finding.id in occupied:
                    finding.id = 'review-' + finding.id
                occupied.add(finding.id)
            analysis.findings = planned_questions + analysis.findings
        issues=[]
        metadata['run_status']='partial' if review_status in ('failed','partial') else 'completed'
        metadata['validation_mode']='editing_integrity_only'
        metadata['human_review_required']=True
        metadata['elapsed_seconds']=round(time.monotonic()-start,3)
        final=FinalModel(architecture=arch,analysis=analysis,validation_issues=issues,
                         source_catalog=catalog,run_metadata=metadata,review_status=review_status)
        write_outputs(final,str(out));note('Tamamlandı. Sonuç mühendis incelemesi gerektirir.')
        return final
    except Exception as exc:
        metadata['run_status']='failed';metadata['error_code']=getattr(exc,'code',type(exc).__name__)
        raise
    finally: save()
