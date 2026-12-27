from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from engine.glossary import GlossaryStore
from engine.models import JobData, JobSummary


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class JobStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.jobs_dir = data_dir / "jobs"
        self.exports_dir = data_dir / "exports"
        self.models_dir = data_dir / "models"
        self.glossaries_dir = data_dir / "glossaries"
        self.translation_cache_path = data_dir / "translation_cache.json"
        for d in (self.jobs_dir, self.exports_dir, self.models_dir, self.glossaries_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.glossaries = GlossaryStore(self.glossaries_dir)

    def create_job_dir(self) -> tuple[str, Path]:
        job_id = uuid.uuid4().hex[:12]
        jdir = self.jobs_dir / job_id
        (jdir / "images").mkdir(parents=True, exist_ok=True)
        return job_id, jdir

    def job_dir(self, job_id: str) -> Path:
        safe = "".join(ch for ch in job_id if ch.isalnum() or ch in ("-", "_"))
        if not safe or safe != job_id:
            raise ValueError("非法的任务 ID")
        return self.jobs_dir / safe

    def source_pdf(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "source.pdf"

    def images_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "images"

    def page_image(self, job_id: str, page_num: int) -> Path:
        return self.images_dir(job_id) / f"page_{int(page_num)}.png"

    def json_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "job.json"

    def save_job(self, job: JobData) -> JobData:
        job.updated_at = _now_iso()
        path = self.json_path(job.job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)
        return job

    def load_job(self, job_id: str) -> Optional[JobData]:
        path = self.json_path(job_id)
        if not path.exists():
            return None
        return JobData.model_validate_json(path.read_text(encoding="utf-8"))

    def list_jobs(self) -> List[JobSummary]:
        summaries: List[JobSummary] = []
        if not self.jobs_dir.exists():
            return summaries
        for entry in self.jobs_dir.iterdir():
            if not entry.is_dir():
                continue
            jp = entry / "job.json"
            if not jp.exists():
                continue
            try:
                job = JobData.model_validate_json(jp.read_text(encoding="utf-8"))
                total_rows = sum(len(p.rows) for p in job.pages)
                item_rows = sum(sum(1 for r in p.rows if r.row_type == "item") for p in job.pages)
                audit_passed = sum(sum(1 for c in p.audit_checks if c.status == "passed") for p in job.pages)
                audit_failed = sum(sum(1 for c in p.audit_checks if c.status == "mismatch") for p in job.pages)
                warning_count = sum(len(p.warnings) + len(p.audit_issues) for p in job.pages)
                summaries.append(
                    JobSummary(
                        job_id=job.job_id,
                        filename=job.filename,
                        source_path=job.source_path,
                        created_at=job.created_at,
                        updated_at=job.updated_at,
                        page_count=job.page_count,
                        mode=job.mode,
                        total_rows=total_rows,
                        item_rows=item_rows,
                        audit_passed=audit_passed,
                        audit_failed=audit_failed,
                        warning_count=warning_count,
                        translated=job.translated,
                    )
                )
            except Exception:
                continue
        summaries.sort(key=lambda s: s.updated_at, reverse=True)
        return summaries

    def delete_job(self, job_id: str) -> bool:
        jdir = self.job_dir(job_id)
        if not jdir.exists():
            return False
        shutil.rmtree(jdir)
        return True
