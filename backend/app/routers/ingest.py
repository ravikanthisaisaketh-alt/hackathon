from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import require_roles
from ..models import User
from ..services.ingestion import KINDS, IngestFileError, ingest_csv, template_csv

router = APIRouter(prefix="/api/ingest", tags=["ingest"])

# Who may load what. Field workers report cases (for their own district only); capacity and
# supply data come from DMHO / admin.
ROLE_FOR_KIND = {
    "cases": ("field_worker", "dmho", "admin"),
    "hospital_status": ("dmho", "admin"),
    "hospital_supplies": ("dmho", "admin"),
}


@router.get("/templates/{kind}")
def template(kind: str, db: Session = Depends(get_db), user: User = Depends(require_roles("field_worker", "dmho", "admin"))):
    if kind not in KINDS:
        raise HTTPException(404, f"Unknown kind. Use one of: {', '.join(KINDS)}")
    return Response(template_csv(kind, db), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{kind}_template.csv"'})


@router.post("/{kind}")
async def upload(kind: str, file: UploadFile = File(...), dry_run: bool = Form(False), strict: bool = Form(False),
                 db: Session = Depends(get_db), user: User = Depends(require_roles("field_worker", "dmho", "admin"))):
    if kind not in KINDS:
        raise HTTPException(404, f"Unknown kind. Use one of: {', '.join(KINDS)}")
    if user.role not in ROLE_FOR_KIND[kind]:
        raise HTTPException(403, f"Your role cannot upload '{kind}' data.")
    limit = get_settings().max_upload_bytes
    content = await file.read(limit + 1)  # never buffer more than limit+1 bytes
    restrict = user.district_id if user.role == "field_worker" else None
    try:
        res = ingest_csv(db, kind, content, file.filename or "upload.csv", user, dry_run=dry_run, strict=strict,
                         restrict_district_id=restrict)
    except IngestFileError as e:
        raise HTTPException(422, {"message": "File rejected", "errors": e.messages})
    return res.asdict()
