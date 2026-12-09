from uuid import uuid4

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..core.auth import get_current_user
from ..db import get_db
from ..models import BrandProfile
from ..schemas import BrandProfileEnvelope, BrandProfileResponse, BrandProfileUpdate
from ..services.notifications import audit

router = APIRouter(prefix="/api/brands", tags=["brands"])


@router.get("/me", response_model=BrandProfileEnvelope)
def read_brand_profile(db: Session = Depends(get_db), user=Depends(get_current_user)):
    profile = db.query(BrandProfile).filter_by(user_id=user.id).first()
    return {"profile": profile}


@router.put("/me", response_model=BrandProfileResponse)
def save_brand_profile(
    payload: BrandProfileUpdate,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    profile = db.query(BrandProfile).filter_by(user_id=user.id).first()
    created = profile is None
    if profile is None:
        profile = BrandProfile(id=uuid4(), user_id=user.id)
        db.add(profile)
    for key, value in payload.model_dump().items():
        setattr(profile, key, value)
    db.flush()
    audit(
        db,
        user.id,
        "brand_profile_created" if created else "brand_profile_updated",
        "brand_profile",
        profile.id,
        {"changed_fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(profile)
    return profile
