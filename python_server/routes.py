"""
FastAPI routes for RushRank
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.responses import StreamingResponse, PlainTextResponse, JSONResponse, Response, HTMLResponse
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
import logging
import secrets
import string
import asyncio
import asyncpg
import html
from urllib.parse import quote
import os
from uuid import UUID
from datetime import datetime, timezone

from .auth import get_current_user, get_optional_user
from .site import public_site_url
from . import email_sender
from .models import *
from .database import get_db
from .services import (
    UserService,
    ChapterService,
    PNMService,
    VotingService,
    EventService,
    ExportService,
    NoteService,
    TagService,
    UploadService,
    QuestionnaireService,
    InvitationService
)
from .bid_list import BidListService
from . import audit
from .live_round import add_to_live_session
from . import merge as merge_service
from .csv_import import parse_and_import
from .rate_limit import limiter, get_ip_rate_limit_key, VOTE_RATE_LIMIT, AUTH_RATE_LIMIT, WRITE_RATE_LIMIT
from .websocket import manager as ws_manager
from .slideshow import SlideshowService, HttpPhotoFetcher

logger = logging.getLogger(__name__)

router = APIRouter()

# Initialize services
user_service = UserService()
chapter_service = ChapterService()
pnm_service = PNMService()
voting_service = VotingService()
event_service = EventService()
export_service = ExportService()
note_service = NoteService()
tag_service = TagService()
upload_service = UploadService()
questionnaire_service = QuestionnaireService()
invitation_service = InvitationService()
bid_list_service = BidListService()

# Auth endpoints
@router.get("/me", response_model=UserProfile)
async def get_current_user_profile(
    current_user: dict = Depends(get_current_user)
):
    """Get current user profile with memberships"""
    return await user_service.get_user_profile(current_user["user_id"])


class ProfileUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


@router.patch("/me", response_model=UserProfile)
async def update_current_user_profile(
    payload: ProfileUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Set the name other members see beside this person's notes and contacts.

    The profile page used to save the name to Supabase's user metadata only, so
    `users.name` stayed empty and the app showed an email address or "A brother".
    """
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be blank")
    await get_db().execute_command(
        "UPDATE users SET name = $2 WHERE id = $1::uuid", current_user["user_id"], name
    )
    return await user_service.get_user_profile(current_user["user_id"])

# Membership management endpoints
@router.get("/memberships")
async def list_memberships(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """List all memberships for a chapter with user details (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    
    db = get_db()
    rows = await db.execute_query("""
        SELECT 
            m.id, m.user_id, m.role, m.created_at,
            u.email, u.created_at as user_created_at
        FROM memberships m
        JOIN users u ON u.id = m.user_id
        WHERE m.chapter_id = $1
        ORDER BY m.created_at DESC
    """, chapter_id)
    
    return [
        {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "email": row["email"],
            "role": row["role"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "user_created_at": row["user_created_at"].isoformat() if row["user_created_at"] else None,
        }
        for row in rows
    ]

@router.post("/memberships/invite")
@limiter.limit(WRITE_RATE_LIMIT)
async def invite_member(
    request: Request,
    payload: Dict[str, Any],
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Invite a member by creating account and sending invitation email (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    
    # Support both single email and bulk invites
    email = payload.get("email")
    emails = payload.get("emails")  # For bulk invites - array of emails
    role = payload.get("role", "member")
    
    # Validate role
    valid_roles = ["admin", "member", "observer"]
    if role not in valid_roles:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}")
    
    # Determine if single or bulk invite
    if emails and isinstance(emails, list):
        # Bulk invite
        if len(emails) == 0:
            raise HTTPException(status_code=400, detail="No emails provided")
        
        results = []
        errors = []
        
        for email_addr in emails:
            email_addr = email_addr.strip().lower()
            if not email_addr:
                continue
            
            try:
                result = await invitation_service.invite_user(
                    email_addr, 
                    chapter_id, 
                    role, 
                    current_user["user_id"]
                )
                results.append({
                    "email": email_addr,
                    "success": True,
                    "user_id": result["user_id"]
                })
            except HTTPException as e:
                errors.append({
                    "email": email_addr,
                    "error": e.detail
                })
            except Exception as e:
                logger.error(f"Error inviting {email_addr}: {e}", exc_info=True)
                errors.append({
                    "email": email_addr,
                    "error": str(e)
                })
        
        return APIResponse(
            success=True,
            message=f"Processed {len(results)} invitations, {len(errors)} errors",
            data={
                "successful": results,
                "errors": errors,
                "total": len(results) + len(errors),
                "succeeded": len(results),
                "failed": len(errors)
            }
        )
    elif email:
        # Single invite
        try:
            result = await invitation_service.invite_user(
                email, 
                chapter_id, 
                role, 
                current_user["user_id"]
            )
            return APIResponse(
                success=True,
                message=f"Invitation sent to {email}",
                data={
                    "email": email,
                    "role": role,
                    "user_id": result["user_id"],
                    "email_sent": result["email_sent"]
                }
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error inviting user: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Failed to invite user: {str(e)}")
    else:
        raise HTTPException(status_code=400, detail="email or emails required")

@router.put("/memberships/{membership_id}")
async def update_membership_role(
    membership_id: str,
    payload: Dict[str, str],
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Update membership role (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    
    new_role = payload.get("role")
    if not new_role:
        raise HTTPException(status_code=400, detail="role required")
    
    # Validate role
    valid_roles = ["admin", "member", "observer"]
    if new_role not in valid_roles:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}")
    
    db = get_db()
    
    # Verify membership belongs to chapter
    membership = await db.execute_one("""
        SELECT chapter_id, user_id, role FROM memberships WHERE id = $1
    """, membership_id)

    if not membership:
        raise HTTPException(status_code=404, detail="Membership not found")

    if str(membership["chapter_id"]) != chapter_id:
        raise HTTPException(status_code=403, detail="Membership does not belong to this chapter")

    if membership["role"] == "admin" and new_role != "admin":
        other_admins = await db.execute_one("""
            SELECT COUNT(*) AS n FROM memberships
            WHERE chapter_id = $1 AND role = 'admin' AND id <> $2
        """, chapter_id, membership_id)
        if not other_admins or other_admins["n"] == 0:
            raise HTTPException(
                status_code=409,
                detail="A chapter needs at least one admin. Make someone else an admin first.",
            )

    # Update role
    await db.execute_command("""
        UPDATE memberships
        SET role = $1
        WHERE id = $2
    """, new_role, membership_id)

    await audit.record(
        chapter_id, current_user["user_id"], "membership.role_change",
        entity_type="membership", entity_id=membership_id,
        before={"role": membership["role"], "user_id": str(membership["user_id"])},
        after={"role": new_role},
    )

    # Return updated membership
    updated = await db.execute_one("""
        SELECT m.id, m.user_id, m.role, m.created_at, u.email
        FROM memberships m
        JOIN users u ON u.id = m.user_id
        WHERE m.id = $1
    """, membership_id)
    
    return {
        "id": str(updated["id"]),
        "user_id": str(updated["user_id"]),
        "email": updated["email"],
        "role": updated["role"],
        "created_at": updated["created_at"].isoformat() if updated["created_at"] else None,
    }

# Chapter endpoints
@router.get("/chapters", response_model=List[Chapter])
async def get_user_chapters(
    current_user: dict = Depends(get_current_user)
):
    """Get chapters where user is a member"""
    user_id = current_user["user_id"]
    email = current_user.get("email", "unknown")
    logger.info(f"Getting chapters for user_id={user_id}, email={email}")
    chapters = await chapter_service.get_user_chapters(user_id)
    logger.info(f"Found {len(chapters)} chapters for user_id={user_id}")
    if len(chapters) == 0:
        logger.warning(f"User {email} (id={user_id}) has no chapter memberships")
    return chapters

class ProvisionRequest(BaseModel):
    fraternity_name: str
    school: str
    chapter_name: str
    admin_name: str


@router.post("/chapters/provision")
async def provision_chapter_route(
    req: ProvisionRequest,
    current_user: dict = Depends(get_current_user),
):
    """Idempotently provision a chapter for a user with auto-detected theme."""
    return await chapter_service.provision_chapter(
        user_id=current_user["user_id"],
        fraternity_name=req.fraternity_name,
        school=req.school,
        chapter_name=req.chapter_name,
        admin_name=req.admin_name,
    )


# Theme models
class ThemePatch(BaseModel):
    enabled: bool
    accent_hex: Optional[str] = Field(default=None)
    source: str = Field(default="manual")


# Theme endpoints
@router.get("/chapters/me/theme")
async def get_my_theme(current_user: dict = Depends(get_current_user)):
    """Get current user's chapter theme."""
    chapter_id = await chapter_service.get_user_chapter_id(current_user["user_id"])
    return await chapter_service.get_theme(chapter_id)


@router.patch("/chapters/me/theme")
async def patch_my_theme(
    patch: ThemePatch,
    current_user: dict = Depends(get_current_user),
):
    """Update current user's chapter theme (admin only)."""
    chapter_id = await chapter_service.get_user_chapter_id(current_user["user_id"])
    try:
        return await chapter_service.update_theme(
            chapter_id, current_user["user_id"], patch.model_dump()
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/fraternity-colors")
async def list_fraternity_colors():
    """List all 30 fraternity colors for signup wizard / theme UI."""
    return await chapter_service.list_fraternity_colors()


# Bid list models
class CreateBidListRequest(BaseModel):
    source_round_id: str
    name: str
    bid_cap: Optional[int] = None


class UpdateEntryRequest(BaseModel):
    bucket: str
    position: int


# Bid list helper
async def _require_admin_or_exec(current_user: dict) -> tuple[str, str]:
    """Return (chapter_id, role). Raises 403 if not admin/exec."""
    chapter_id = await chapter_service.get_user_chapter_id(current_user["user_id"])
    role = await chapter_service.get_user_role(chapter_id, current_user["user_id"])
    if role not in ("admin", "exec"):
        raise HTTPException(status_code=403, detail="Admin or exec role required")
    return chapter_id, role


# Bid list routes
@router.get("/chapters/me/bid-list")
async def get_my_bid_list(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    return await bid_list_service.get_with_entries(active["id"])


@router.post("/chapters/me/bid-list")
async def create_my_bid_list(
    req: CreateBidListRequest,
    current_user: dict = Depends(get_current_user),
):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    return await bid_list_service.create_from_round(
        chapter_id=chapter_id,
        source_round_id=req.source_round_id,
        name=req.name,
        bid_cap=req.bid_cap,
        user_id=current_user["user_id"],
    )


@router.post("/chapters/me/bid-list/lock")
async def acquire_my_bid_list_lock(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    return await bid_list_service.acquire_lock(active["id"], current_user["user_id"])


@router.post("/chapters/me/bid-list/lock/refresh")
async def refresh_my_bid_list_lock(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    return await bid_list_service.refresh_lock(active["id"], current_user["user_id"])


@router.delete("/chapters/me/bid-list/lock")
async def release_my_bid_list_lock(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        return {"ok": True}
    await bid_list_service.release_lock(active["id"], current_user["user_id"])
    return {"ok": True}


@router.patch("/chapters/me/bid-list/entries/{pnm_id}")
async def patch_my_bid_list_entry(
    pnm_id: str,
    req: UpdateEntryRequest,
    current_user: dict = Depends(get_current_user),
):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    return await bid_list_service.update_entry(
        active["id"], pnm_id, req.bucket, req.position, current_user["user_id"],
    )


class OutcomeRequest(BaseModel):
    outcome: str
    declined_reason: Optional[str] = None


@router.patch("/chapters/me/bid-list/entries/{pnm_id}/outcome")
async def set_bid_outcome(
    pnm_id: str,
    payload: OutcomeRequest,
    current_user: dict = Depends(get_current_user)
):
    """Record what happened to a bid: offered, accepted, or declined.

    Deliberately not gated behind the editor lock. The lock exists so two
    people do not reorder the board against each other; recording that someone
    accepted is a fact arriving from the outside world, often days later and
    from whoever happens to hear it first.
    """
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")

    result = await bid_list_service.set_outcome(
        active["id"], pnm_id, payload.outcome,
        current_user["user_id"], payload.declined_reason,
    )

    await audit.record(
        chapter_id, current_user["user_id"], "bid.outcome",
        entity_type="pnm", entity_id=pnm_id,
        after={"outcome": result["outcome"], "declined_reason": result["declined_reason"]},
    )
    return result


@router.post("/chapters/me/bid-list/finalize")
async def finalize_my_bid_list(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    result = await bid_list_service.finalize(active["id"], current_user["user_id"])
    await audit.record(
        chapter_id, current_user["user_id"], "bid_list.finalize",
        entity_type="bid_list", entity_id=active["id"],
        after={"finalized_at": str(result.get("finalized_at"))},
    )
    return result


@router.get("/chapters/me/bid-list/export/csv")
async def export_my_bid_list_csv(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    csv_text = await bid_list_service.export_csv(active["id"])
    return PlainTextResponse(
        csv_text, media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="bid-list.csv"'},
    )


@router.get("/chapters/me/bid-list/export/pdf")
async def export_my_bid_list_pdf(current_user: dict = Depends(get_current_user)):
    chapter_id, _ = await _require_admin_or_exec(current_user)
    active = await bid_list_service.get_active(chapter_id)
    if not active:
        raise HTTPException(status_code=404, detail="No bid list yet")
    pdf_bytes = await bid_list_service.export_pdf(active["id"])
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="bid-list.pdf"'},
    )


# ---------------------------------------------------------------------------
# Public (unauthenticated) endpoints
#
# /intake is handed to a PNM standing at a rush table. It used to call the
# authenticated /chapters endpoint to discover which chapter it belonged to,
# which 401s for a logged-out visitor -- leaving chapter_id null and the form
# permanently unsubmittable. These take the chapter from the URL instead.
#
# Both are rate limited: they are the only unauthenticated write path in the API.
# ---------------------------------------------------------------------------

@router.get("/public/chapters/{chapter_id}")
@limiter.limit(WRITE_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def get_public_chapter(chapter_id: str, request: Request):
    """Minimal chapter info for the public intake form. No auth."""
    db = get_db()
    row = await db.execute_one(
        "SELECT id, name, theme FROM chapters WHERE id = $1", chapter_id
    )
    if not row:
        raise HTTPException(status_code=404, detail="Chapter not found")
    theme = row["theme"]
    if isinstance(theme, str):
        import json as _json
        theme = _json.loads(theme)
    # The chapter's intake questions, so the public form can ask them. Only
    # the question text, type and whether it is required leave the server.
    questionnaire = await questionnaire_service.get_active_questions(str(row["id"]))
    return {"id": str(row["id"]), "name": row["name"], "theme": theme, "questionnaire": questionnaire}


class PublicIntake(PNMCreate):
    """The public intake body: a PNM, plus answers to the chapter's questions.

    Answers ride along with the PNM rather than going to POST
    /pnms/{id}/answers, which needs a signed-in member. Keys are
    "questionnaire-<question id>", as the intake form names its fields.
    """
    answers: Optional[Dict[str, str]] = None


@router.post("/public/chapters/{chapter_id}/intake")
@limiter.limit(WRITE_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def public_intake(
    chapter_id: str,
    pnm_data: PublicIntake,
    request: Request,
    source: Optional[str] = Query(
        None,
        description="Where the link was shared: instagram, tabling, referral. "
                    "Set by the shareable link so the chapter can see which "
                    "channel actually converts.",
    ),
):
    """Self-registration. No auth; the chapter comes from the URL.

    Serves two flows off one endpoint. At a rush table a brother hands over a
    phone and the person becomes a PNM. From the link in the chapter's Instagram
    bio, months earlier, they become a *prospect* -- somebody to follow up with,
    not a candidate to vote on. The caller says which via `stage`.
    """
    db = get_db()
    exists = await db.execute_one("SELECT 1 FROM chapters WHERE id = $1", chapter_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Chapter not found")

    if source and not pnm_data.source:
        try:
            pnm_data.source = PNMSource(source.lower())
        except ValueError:
            # An unrecognized ?source= is a mistyped link, not a reason to lose
            # the submission. The trigger in 0015 folds it to 'other' anyway.
            pnm_data.source = PNMSource.OTHER
    if not pnm_data.source:
        pnm_data.source = PNMSource.INTEREST_FORM

    # Nobody self-registers as anything but the front of the funnel.
    if pnm_data.stage not in (PNMStage.PROSPECT, PNMStage.PNM):
        pnm_data.stage = PNMStage.PNM
    # A public form can never assign an owner.
    pnm_data.owner_user_id = None
    # Nor a photo link: the form never sends one, and photos are added
    # afterwards by a signed-in member through the upload routes.
    pnm_data.photo_url = None

    answers = pnm_data.answers
    created = await pnm_service.create_pnm(PNMCreate(**pnm_data.model_dump(exclude={"answers"})), chapter_id)
    if answers:
        try:
            await questionnaire_service.save_public_answers(chapter_id, created.id, answers)
        except Exception:
            # The PNM is what matters at the rush table; a failed answer save
            # must not turn a successful sign-up into an error screen.
            logger.exception("Could not save intake answers for PNM %s", created.id)
    return created


@router.post("/public/demo-session")
@limiter.limit(AUTH_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def create_demo_session(request: Request):
    """Sign a visitor into the seeded read-only demo chapter.

    The credentials stay on the server. The obvious alternative -- shipping the
    demo password as NEXT_PUBLIC_DEMO_PASSWORD -- bakes a real credential into
    every client bundle permanently, and it is the same Supabase project that
    holds real chapters.

    Read-only is enforced in `auth.get_current_user`, not here: the demo account
    holds only `observer` memberships, and every non-GET request from an
    observer-only user is rejected. So even if these tokens leak, they cannot
    write.

    404s when the demo is not configured for this deployment, which is what
    tells the landing page to keep its in-page demo instead.
    """
    email = os.getenv("DEMO_USER_EMAIL")
    password = os.getenv("DEMO_USER_PASSWORD")
    supabase_url = os.getenv("SUPABASE_URL")
    anon_key = os.getenv("SUPABASE_ANON_KEY")

    if not (email and password and supabase_url and anon_key):
        raise HTTPException(status_code=404, detail="Demo mode is not enabled")

    import httpx
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            f"{supabase_url}/auth/v1/token",
            params={"grant_type": "password"},
            json={"email": email, "password": password},
            headers={"apikey": anon_key, "Content-Type": "application/json"},
        )

    if response.status_code != 200:
        logger.error(f"Demo sign-in failed: {response.status_code} {response.text[:200]}")
        raise HTTPException(status_code=503, detail="Demo account is unavailable")

    data = response.json()
    return {
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        "expires_in": data.get("expires_in"),
    }


# ---------------------------------------------------------------------------
# Academic eligibility
#
# Most chapters have a GPA minimum and most campuses require the chapter to
# certify that every man it bids meets it. The exception process is the part
# that matters: a chapter will bid someone below the floor, and today that
# decision lives in a group chat and leaves no record.
# ---------------------------------------------------------------------------

def _eligibility(gpa, min_gpa, waived) -> str:
    """One of: no_minimum | unknown | waived | eligible | below.

    `unknown` is deliberately not `below`. A transfer in his first semester
    genuinely has no GPA on file, and showing him as failing a check nobody has
    run yet would get him cut for a missing spreadsheet row.
    """
    if min_gpa is None:
        return "no_minimum"
    if waived:
        return "waived"
    if gpa is None:
        return "unknown"
    return "eligible" if gpa >= min_gpa else "below"


@router.patch("/pnms/{pnm_id}/gpa", response_model=APIResponse)
async def update_pnm_gpa(
    pnm_id: str,
    payload: GpaUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Record a PNM's GPA. Any member -- this is data entry, not a decision."""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)

    db = get_db()
    await db.execute_command(
        "UPDATE pnms SET gpa = $2 WHERE id = $1::uuid", pnm_id, payload.gpa
    )
    return APIResponse(success=True, message="GPA updated")


@router.post("/pnms/{pnm_id}/gpa-waiver")
async def set_gpa_waiver(
    pnm_id: str,
    payload: GpaWaiverRequest,
    current_user: dict = Depends(get_current_user)
):
    """Grant or revoke an exception to the chapter's GPA floor (admin or exec).

    A reason is mandatory, and the grant is written to `audit_log`. The point is
    that "why was he bid at 2.4 against a 2.5 floor" has an answer in March.
    """
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")

    role = await chapter_service.get_user_role(pnm.chapter_id, current_user["user_id"])
    if role not in ("admin", "exec"):
        raise HTTPException(status_code=403, detail="Admin or exec role required")

    reason = (payload.reason or "").strip()
    if payload.waived and not reason:
        raise HTTPException(
            status_code=400,
            detail="A waiver needs a reason -- it is the record of why the exception was made",
        )

    db = get_db()
    row = await db.execute_one(
        """UPDATE pnms
              SET gpa_waived = $2,
                  gpa_waived_reason = CASE WHEN $2 THEN $3 ELSE NULL END,
                  gpa_waived_by_user_id = CASE WHEN $2 THEN $4::uuid ELSE NULL END,
                  gpa_waived_at = CASE WHEN $2 THEN NOW() ELSE NULL END
            WHERE id = $1::uuid
        RETURNING gpa, gpa_waived, gpa_waived_reason""",
        pnm_id, payload.waived, reason or None, current_user["user_id"],
    )

    await audit.record(
        pnm.chapter_id, current_user["user_id"],
        "pnm.gpa_waiver" if payload.waived else "pnm.gpa_waiver_revoked",
        entity_type="pnm", entity_id=pnm_id,
        after={"name": pnm.name, "gpa": float(row["gpa"]) if row["gpa"] is not None else None,
               "reason": row["gpa_waived_reason"]},
    )

    return {
        "pnm_id": pnm_id,
        "gpa_waived": row["gpa_waived"],
        "gpa_waived_reason": row["gpa_waived_reason"],
    }


@router.get("/chapters/{chapter_id}/min-gpa")
async def get_chapter_min_gpa(
    chapter_id: str,
    current_user: dict = Depends(get_current_user)
):
    """The chapter's GPA floor, or null when the check is off. Any member may read it."""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    row = await get_db().execute_one(
        "SELECT min_gpa FROM chapters WHERE id = $1::uuid", chapter_id
    )
    return {"min_gpa": float(row["min_gpa"]) if row and row["min_gpa"] is not None else None}


@router.put("/chapters/{chapter_id}/min-gpa")
async def set_chapter_min_gpa(
    chapter_id: str,
    payload: GpaUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Set the chapter's GPA floor (admin only). None turns the check off."""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)

    db = get_db()
    await db.execute_command(
        "UPDATE chapters SET min_gpa = $2 WHERE id = $1::uuid", chapter_id, payload.gpa
    )
    await audit.record(
        chapter_id, current_user["user_id"], "chapter.min_gpa",
        entity_type="chapter", entity_id=chapter_id,
        after={"min_gpa": payload.gpa},
    )
    return {"min_gpa": payload.gpa}


# ---------------------------------------------------------------------------
# Duplicate merge
#
# The roster has four ways in -- intake form, CSV import, walk-ups, and the
# interest link -- so the same person arrives more than once routinely. Import
# refuses to insert a duplicate it recognises; this reunites the two rows that
# already exist, whose notes and attendance are otherwise split.
# ---------------------------------------------------------------------------

class MergeRequest(BaseModel):
    """`winner` survives; `loser` is folded into it and deleted."""
    loser_id: str


@router.get("/chapters/{chapter_id}/duplicates")
async def list_duplicates(
    chapter_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Rows that look like the same person, strongest signal first."""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    return {"groups": await merge_service.find_duplicate_groups(chapter_id)}


@router.post("/pnms/{winner_id}/merge")
async def merge_pnm(
    winner_id: str,
    payload: MergeRequest,
    current_user: dict = Depends(get_current_user)
):
    """Fold one PNM into another. Admin only -- this deletes a row.

    Irreversible from the UI, so the before-state of both rows is written to
    `audit_log` before the response returns.
    """
    winner = await pnm_service.get_pnm(winner_id)
    if not winner:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_admin_access(current_user["user_id"], winner.chapter_id)

    result = await merge_service.merge_pnms(winner_id, payload.loser_id)

    await audit.record(
        result["chapter_id"], current_user["user_id"], "pnm.merge",
        entity_type="pnm", entity_id=winner_id,
        before=result["before"],
        after={
            "moved": result["moved"],
            "dropped_as_duplicate": result["dropped_as_duplicate"],
            "fields_filled": result["fields_filled"],
        },
    )
    return result


# PNM endpoints
@router.get("/pnms")
async def get_pnms(
    chapter_id: str = Query(..., description="Chapter ID"),
    include_archived: bool = Query(False, description="Include archived PNMs"),
    stage: Optional[str] = Query(
        None,
        description="Filter by pipeline stage. Defaults to everyone in formal "
                    "rush (pnm/bid/pledged); pass 'all' to include prospects.",
    ),
    search: Optional[str] = Query(
        None, max_length=100,
        description="Only PNMs whose name or email contains this text.",
    ),
    current_user: dict = Depends(get_current_user)
):
    """Get PNMs for a chapter with stats"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)

    db = get_db()

    # `archived` is guaranteed present by 0013; the include_archived flag simply
    # widens the filter.
    query = """
        SELECT
            p.id, p.chapter_id, p.name, p.email, p.phone, p.major, p.hometown, p.year,
            p.photo_url, p.created_at, p.archived,
            p.gpa, p.gpa_waived, p.gpa_waived_reason,
            (SELECT c.min_gpa FROM chapters c WHERE c.id = p.chapter_id) AS min_gpa,
            p.stage, p.source, p.instagram_handle, p.contact_status,
            p.owner_user_id, p.last_contacted_at,
            COALESCE(ARRAY(
                SELECT t.label FROM pnm_tags pt
                JOIN tags t ON t.id = pt.tag_id
                WHERE pt.pnm_id = p.id
            ), ARRAY[]::text[]) AS tags,
            (
                SELECT COUNT(DISTINCT ea.event_id)
                FROM event_attendance ea
                JOIN events e ON e.id = ea.event_id
                WHERE ea.pnm_id = p.id AND e.is_active = true
            ) as attendance_count,
            (
                SELECT COUNT(DISTINCT e.id)
                FROM events e
                WHERE e.chapter_id = p.chapter_id AND e.is_active = true
            ) as total_events,
            COALESCE(
                ROUND(
                    (COUNT(CASE WHEN v.value = 'YES' THEN 1 END)::numeric /
                     NULLIF(COUNT(v.id), 0) * 100)
                ), 0
            ) as yes_percentage,
            COUNT(CASE WHEN v.favorite = true THEN 1 END) > 0 as is_favorite,
            COUNT(CASE WHEN v.favorite = true THEN 1 END) as favorite_count,
            -- How many brothers have actually spoken to him. Subqueries rather
            -- than another LEFT JOIN: joining a second one-to-many alongside
            -- votes would multiply the rows and inflate every vote count above.
            (SELECT COUNT(DISTINCT c.user_id) FROM pnm_contacts c WHERE c.pnm_id = p.id)
                AS met_count,
            EXISTS (SELECT 1 FROM pnm_contacts c
                     WHERE c.pnm_id = p.id AND c.user_id = $2::uuid) AS met_by_me
        FROM pnms p
        LEFT JOIN votes v ON v.pnm_id = p.id
        WHERE p.chapter_id = $1
    """

    if not include_archived:
        query += " AND p.archived = false"

    # The roster is people in formal rush. Prospects live on the pipeline board
    # until someone converts them, so they must not silently pad the PNM count,
    # the analytics, or a voting round's candidate list.
    # $2 is the viewer, for met_by_me above. A stage filter therefore starts at
    # $3, which the len(params) numbering below takes care of.
    params: list = [chapter_id, current_user["user_id"]]
    if stage == "all":
        pass
    elif stage:
        params.append(stage)
        query += f" AND p.stage = ${len(params)}"
    else:
        query += " AND p.stage <> 'prospect'"

    # The check-in page has always sent ?search=; it was ignored, so typing a
    # name listed the whole roster and "the first result" was whoever sorted
    # first. Every word must match, so "arlo men" finds Arlo Mendoza.
    for word in (search if isinstance(search, str) else "").split()[:5]:
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{escaped}%")
        query += f" AND (p.name ILIKE ${len(params)} OR p.email ILIKE ${len(params)})"

    query += """
        GROUP BY p.id, p.chapter_id, p.name, p.email, p.phone, p.major, p.hometown, p.year,
                 p.photo_url, p.created_at, p.archived,
                 p.gpa, p.gpa_waived, p.gpa_waived_reason,
                 p.stage, p.source, p.instagram_handle, p.contact_status,
                 p.owner_user_id, p.last_contacted_at
        ORDER BY p.name
    """

    rows = await db.execute_query(query, *params)


    return [
        {
            "id": str(row["id"]),
            "chapter_id": str(row["chapter_id"]),
            "name": row["name"],
            "email": row["email"] if "email" in row else None,
            "phone": row["phone"] if "phone" in row else None,
            "major": row["major"],
            "hometown": row["hometown"],
            "year": row["year"],
            "photo_url": row["photo_url"],
            "tags": row["tags"] or [],
            "walkout_song": None,
            "weirdest_talent": None,
            "chick_fil_a_order": None,
            "created_at": row["created_at"],
            "archived": row["archived"],
            "attendance_count": row["attendance_count"],
            "total_events": row["total_events"],
            "yes_percentage": float(row["yes_percentage"]) if row["yes_percentage"] else None,
            "is_favorite": bool(row["is_favorite"]),
            "favorite_count": int(row["favorite_count"]) if row["favorite_count"] else 0,
            "gpa": float(row["gpa"]) if row["gpa"] is not None else None,
            "gpa_waived": bool(row["gpa_waived"]),
            "gpa_waived_reason": row["gpa_waived_reason"],
            "min_gpa": float(row["min_gpa"]) if row["min_gpa"] is not None else None,
            "eligibility": _eligibility(row["gpa"], row["min_gpa"], row["gpa_waived"]),
            "stage": row["stage"],
            "source": row["source"],
            "instagram_handle": row["instagram_handle"],
            "contact_status": row["contact_status"],
            "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
            "last_contacted_at": row["last_contacted_at"],
            "met_count": int(row["met_count"] or 0),
            "met_by_me": bool(row["met_by_me"]),
        }
        for row in rows
    ]

@router.post("/pnms", response_model=PNM)
async def create_pnm(
    pnm_data: PNMCreate,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Create new PNM (all members)"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await pnm_service.create_pnm(pnm_data, chapter_id)

# ---------------------------------------------------------------------------
# Pre-rush pipeline
#
# The front half of the funnel: people the chapter is talking to before formal
# rush starts. Same table as PNMs (see migration 0015), so notes, tags and
# photos all work from the first DM.
# ---------------------------------------------------------------------------

@router.get("/chapters/{chapter_id}/pipeline")
async def get_pipeline(
    chapter_id: str,
    mine: bool = Query(False, description="Only prospects this user owns"),
    current_user: dict = Depends(get_current_user)
):
    """Prospect board, plus counts and per-source conversion."""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await pnm_service.list_pipeline(
        chapter_id,
        owner_user_id=current_user["user_id"] if mine else None,
    )

@router.patch("/pnms/{pnm_id}/pipeline")
async def update_pnm_pipeline(
    pnm_id: str,
    patch: PipelineUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Move a prospect: change stage, owner, contact status, or stamp a touch.

    Any member can do this. Claiming a prospect and replying to him is the whole
    job of rush, and gating it behind exec would put the follow-up back in the
    group chat this feature exists to replace.
    """
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)

    # "I'll take this" is the common case by a wide margin, and the sentinel
    # spares every client from having to know its own user id.
    if patch.owner_user_id == "me":
        patch.owner_user_id = current_user["user_id"]

    result = await pnm_service.update_pipeline(pnm_id, patch)

    # A stage change is a real decision -- converting a prospect into formal
    # rush, or marking a bid accepted. Status and owner churn is not, and
    # logging every drag would bury the decisions.
    if result["before"]["stage"] != result["after"]["stage"]:
        # A prospect converted to formal rush during a live session joins it.
        if result["before"]["stage"] == "prospect":
            await add_to_live_session(result["chapter_id"], [pnm_id])
        await audit.record(
            result["chapter_id"], current_user["user_id"], "pnm.stage_change",
            entity_type="pnm", entity_id=pnm_id,
            before={"stage": result["before"]["stage"], "name": result["name"]},
            after={"stage": result["after"]["stage"]},
        )

    return result["after"]

@router.get("/chapters/{chapter_id}/interest-qr")
async def get_interest_qr(
    chapter_id: str,
    source: str = Query("tabling", description="Tagged onto the encoded link"),
    current_user: dict = Depends(get_current_user)
):
    """QR for the public interest form, to print for a tabling sign.

    The same link that goes in the Instagram bio, in a form somebody can point a
    phone at across a table at the activities fair.
    """
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)

    import qrcode
    from io import BytesIO

    site = public_site_url()
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(f"{site}/interest?chapter={chapter_id}&source={source}")
    qr.make(fit=True)

    buf = BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")

@router.get("/chapters/{chapter_id}/pipeline/duplicates")
async def check_pipeline_duplicates(
    chapter_id: str,
    name: str = Query(...),
    email: Optional[str] = Query(None),
    instagram_handle: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user)
):
    """Anyone already in this chapter who might be the same person."""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    matches = await pnm_service.find_possible_duplicates(
        chapter_id, name, email, instagram_handle
    )
    return {"matches": matches}

# ---------------------------------------------------------------------------
# Contact coverage
#
# A brother votes on sixty PNMs having genuinely spoken to maybe fifteen. This
# records which fifteen, so the chapter can tell "forty people know him and half
# said no" from "four people know him and the rest guessed".
# ---------------------------------------------------------------------------

class ContactRequest(BaseModel):
    event_id: Optional[str] = None
    note: Optional[str] = None

@router.post("/pnms/{pnm_id}/contacts")
async def log_pnm_contact(
    pnm_id: str,
    payload: ContactRequest = ContactRequest(),
    current_user: dict = Depends(get_current_user)
):
    """"I've talked to him." Idempotent per event, so a double-tap is harmless."""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)

    return await pnm_service.log_contact(
        pnm_id, current_user["user_id"], payload.event_id, payload.note
    )

@router.delete("/pnms/{pnm_id}/contacts")
async def remove_pnm_contact(
    pnm_id: str,
    event_id: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user)
):
    """Undo a tap. A brother can only remove his own."""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)

    return await pnm_service.remove_contact(pnm_id, current_user["user_id"], event_id)

@router.get("/pnms/{pnm_id}/contacts")
async def get_pnm_contacts(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Who has met him. Names, because a number does not prompt anyone to act."""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)

    summary = await pnm_service.get_contact_summary(pnm_id, current_user["user_id"])
    summary["contacts"] = await pnm_service.list_contacts(pnm_id)
    return summary

@router.post("/pnms/import")
@limiter.limit(WRITE_RATE_LIMIT)
async def import_pnms_csv(
    request: Request,
    file: UploadFile = File(...),
    chapter_id: str = Query(..., description="Chapter ID"),
    dry_run: bool = Query(True, description="Validate and preview without writing"),
    mapping: Optional[str] = Query(None, description="JSON object of csv-column -> pnm-field"),
    current_user: dict = Depends(get_current_user),
):
    """Import a roster from CSV (admin only).

    Call once with dry_run=true to get the preview the operator confirms, then
    again with dry_run=false and the same file to commit. Both calls run the
    same parse and validation, so the second cannot surprise the first.
    """
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)

    mapping_override = None
    if mapping:
        import json as _json
        try:
            mapping_override = _json.loads(mapping)
        except ValueError:
            raise HTTPException(status_code=400, detail="mapping must be valid JSON")
        if not isinstance(mapping_override, dict):
            raise HTTPException(status_code=400, detail="mapping must be a JSON object")

    raw = await file.read()
    result = await parse_and_import(chapter_id, raw, mapping_override, dry_run)

    if not dry_run and result["imported"]:
        await audit.record(
            chapter_id, current_user["user_id"], "pnm.import",
            entity_type="pnm",
            after={
                "filename": file.filename,
                "imported": result["imported"],
                "skipped": result["skipped"],
            },
        )

    return result

@router.get("/pnms/{pnm_id}", response_model=PNM)
async def get_pnm(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get specific PNM with stats"""
    db = get_db()
    
    # We fetch with stats similar to the list view
    query = """
        SELECT 
            p.*,
            (SELECT c.min_gpa FROM chapters c WHERE c.id = p.chapter_id) AS min_gpa,
            COALESCE(ARRAY(
                SELECT t.label FROM pnm_tags pt
                JOIN tags t ON t.id = pt.tag_id
                WHERE pt.pnm_id = p.id
            ), ARRAY[]::text[]) AS tags,
            (
                SELECT COUNT(DISTINCT ea.event_id) 
                FROM event_attendance ea 
                JOIN events e ON e.id = ea.event_id 
                WHERE ea.pnm_id = p.id AND e.is_active = true
            ) as attendance_count,
            (
                SELECT COUNT(DISTINCT e.id) 
                FROM events e 
                WHERE e.chapter_id = p.chapter_id AND e.is_active = true
            ) as total_events
        FROM pnms p
        WHERE p.id = $1
    """
    
    row = await db.execute_one(query, pnm_id)
    if not row:
        raise HTTPException(status_code=404, detail="PNM not found")
    
    await chapter_service.verify_membership(current_user["user_id"], row["chapter_id"])
    
    # Convert row to dict and then to PNM model
    pnm_dict = dict(row)
    pnm_dict["id"] = str(pnm_dict["id"])
    pnm_dict["chapter_id"] = str(pnm_dict["chapter_id"])
    pnm_dict["tags"] = pnm_dict["tags"] or []
    pnm_dict["eligibility"] = _eligibility(
        pnm_dict.get("gpa"), pnm_dict.get("min_gpa"), pnm_dict.get("gpa_waived")
    )
    
    return pnm_dict

@router.get("/pnms/{pnm_id}/qr")
async def get_pnm_qr(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get QR code image for PNM"""
    from fastapi.responses import RedirectResponse
    
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    
    # Get QR code URL from database or generate if missing
    db = get_db()
    query = "SELECT qr_code_url FROM pnms WHERE id = $1"
    row = await db.execute_one(query, pnm_id)
    
    qr_code_url = row["qr_code_url"] if row and "qr_code_url" in row else None
    
    # If no QR code exists, generate it
    if not qr_code_url:
        qr_code_url = await pnm_service.generate_qr_code(pnm_id)
        if qr_code_url:
            # Update database
            update_query = "UPDATE pnms SET qr_code_url = $1 WHERE id = $2"
            try:
                await db.execute_command(update_query, qr_code_url, pnm_id)
            except Exception as e:
                # Column might not exist yet
                pass
    
    if not qr_code_url:
        raise HTTPException(status_code=500, detail="Failed to generate QR code")
    
    # Redirect to the QR code image URL
    return RedirectResponse(url=qr_code_url)

@router.put("/pnms/{pnm_id}", response_model=PNM)
async def update_pnm(
    pnm_id: str,
    pnm_data: PNMCreate,
    current_user: dict = Depends(get_current_user)
):
    """Update PNM (all members)"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    return await pnm_service.update_pnm(pnm_id, pnm_data)

@router.delete("/pnms/{pnm_id}", response_model=APIResponse)
async def delete_pnm(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Delete PNM (admin only)"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    
    await chapter_service.verify_admin_access(current_user["user_id"], pnm.chapter_id)
    success = await pnm_service.delete_pnm(pnm_id)

    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete PNM")

    await audit.record(
        pnm.chapter_id, current_user["user_id"], "pnm.delete",
        entity_type="pnm", entity_id=pnm_id,
        before={"name": pnm.name, "email": pnm.email},
    )

    return APIResponse(success=True, message="PNM deleted successfully")

@router.post("/pnms/bulk-archive", response_model=APIResponse)
async def bulk_archive_pnms(
    request: BulkArchiveRequest,
    current_user: dict = Depends(get_current_user)
):
    """Archive or unarchive multiple PNMs (admin only)"""
    if not request.pnm_ids:
        raise HTTPException(status_code=400, detail="No PNM IDs provided")
    
    db = get_db()
    
    # Verify all PNMs belong to chapters the user has admin access to: one
    # lookup for the whole list, then one admin check per chapter. Checked in
    # the order sent, so the first bad id decides the error as before.
    ids = {}
    for pnm_id in request.pnm_ids:
        try:
            ids[pnm_id] = UUID(pnm_id)
        except ValueError:
            pass  # refused below, when its turn comes
    rows = await db.execute_query(
        "SELECT id, chapter_id FROM pnms WHERE id = ANY($1::uuid[])", list(set(ids.values()))
    )
    chapter_by_pnm = {row["id"]: str(row["chapter_id"]) for row in rows}
    chapter_ids = set()
    for pnm_id in request.pnm_ids:
        if pnm_id not in ids:
            raise HTTPException(status_code=400, detail=f"Invalid PNM id: {pnm_id}")
        chapter_id = chapter_by_pnm.get(ids[pnm_id])
        if chapter_id is None:
            raise HTTPException(status_code=404, detail=f"PNM {pnm_id} not found")
        if chapter_id not in chapter_ids:
            await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
            chapter_ids.add(chapter_id)
    
    # Update all PNMs
    query = """
        UPDATE pnms
        SET archived = $1
        WHERE id = ANY($2::uuid[])
    """
    
    try:
        await db.execute_command(query, request.archived, list(ids.values()))
        action = "archived" if request.archived else "unarchived"
        if not request.archived:
            for cid in chapter_ids:
                await add_to_live_session(cid, request.pnm_ids)
        await audit.record(
            next(iter(chapter_ids), None), current_user["user_id"], "pnm.bulk_archive",
            entity_type="pnm",
            after={"archived": request.archived, "count": len(request.pnm_ids),
                   "pnm_ids": request.pnm_ids},
        )
        return APIResponse(
            success=True,
            message=f"Successfully {action} {len(request.pnm_ids)} PNM(s)"
        )
    except Exception as e:
        logging.error(f"Error bulk archiving PNMs: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to archive/unarchive PNMs")

# PNM export route
class ExportPptxRequest(BaseModel):
    filters: dict = Field(default_factory=dict)
    sort: Optional[str] = None

EXPORT_MAX_PNMS = 200
_LAST_EXPORT_AT: dict[str, float] = {}

@router.post("/pnms/export/pptx")
async def export_pnms_pptx(
    body: ExportPptxRequest,
    current_user: dict = Depends(get_current_user),
):
    import time as _time
    user_id = current_user["user_id"]
    now = _time.monotonic()
    last = _LAST_EXPORT_AT.get(user_id, 0.0)
    if now - last < 30.0:
        raise HTTPException(status_code=429, detail="Please wait before exporting again")
    _LAST_EXPORT_AT[user_id] = now

    chapter_id = await chapter_service.get_user_chapter_id(user_id)
    role = await chapter_service.get_user_role(chapter_id, user_id)
    if role not in ("admin", "exec"):
        raise HTTPException(status_code=403, detail="Admin or exec role required")

    rows = await pnm_service.list_for_export(chapter_id, filters=body.filters, sort=body.sort)
    if not rows:
        raise HTTPException(status_code=400, detail="No PNMs match your filters")
    if len(rows) > EXPORT_MAX_PNMS:
        raise HTTPException(
            status_code=400,
            detail=f"Filter to fewer than {EXPORT_MAX_PNMS} PNMs to export",
        )

    chapter = await chapter_service.get_chapter(chapter_id)
    if not chapter:
        raise HTTPException(status_code=404, detail="Chapter not found")
    theme = await chapter_service.get_theme(chapter_id)

    svc = SlideshowService(storage=HttpPhotoFetcher())
    data = await svc.build_pnm_deck(
        rows,
        chapter={"name": chapter["name"], "fraternity": ""},
        theme=theme,
        exported_at=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )

    slug = (chapter["name"] or "chapter").lower().replace(" ", "-").replace("/", "-")
    filename = f"{slug}-pnms-{datetime.now(timezone.utc).strftime('%Y%m%d')}.pptx"
    return StreamingResponse(
        iter([data]),
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

# PNM photo upload (signed URL)
@router.post("/pnms/upload-url")
async def create_pnm_upload_url(
    payload: Dict[str, str],
    current_user: dict = Depends(get_current_user)
):
    """
    Create a signed upload URL for a PNM photo.
    Body: { pnm_id: string, filename: string }
    """
    pnm_id = payload.get("pnm_id")
    filename = payload.get("filename")
    if not pnm_id or not filename:
        raise HTTPException(status_code=400, detail="pnm_id and filename are required")
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    return await upload_service.create_signed_upload_url(pnm_id, filename)

@router.post("/pnms/{pnm_id}/upload-photo")
async def upload_pnm_photo(
    pnm_id: str,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user)
):
    """Upload PNM photo directly via backend"""
    # Verify access
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    
    # Read file content
    content = await file.read()
    
    # Upload
    logger.info(f"Uploading photo for PNM {pnm_id}, size: {len(content)} bytes")
    public_url = await upload_service.upload_pnm_photo(
        pnm_id=pnm_id, 
        file_bytes=content, 
        content_type=file.content_type or "application/octet-stream", 
        filename=file.filename
    )
    
    # Update PNM with new photo URL
    # We must explicitly construct PNMCreate to keep existing data
    # (Using empty values for required fields that aren't changing is risky if the model validates heavily,
    # but currently PNMCreate is a Pydantic model. We should use existing values.)
    update_data = PNMCreate(
        name=pnm.name,
        email=pnm.email,
        phone=pnm.phone,
        major=pnm.major,
        hometown=pnm.hometown,
        year=pnm.year,
        photo_url=public_url,
        tags=pnm.tags,
        fun_fact=pnm.fun_fact
    )
    return await pnm_service.update_pnm(pnm_id, update_data)

# Notes endpoints
@router.get("/pnms/{pnm_id}/notes", response_model=List[Note])
async def list_notes(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    return await note_service.list_notes(pnm_id)

@router.post("/pnms/{pnm_id}/notes", response_model=Note)
async def create_note(
    pnm_id: str,
    note: NoteCreate,
    current_user: dict = Depends(get_current_user)
):
    if note.pnm_id != pnm_id:
        raise HTTPException(status_code=400, detail="pnm_id mismatch")
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    return await note_service.create_note(note, current_user["user_id"])

@router.delete("/notes/{note_id}", response_model=APIResponse)
async def delete_note(
    note_id: str,
    current_user: dict = Depends(get_current_user)
):
    # Admin only - resolve chapter via join
    # For simplicity, fetch pnm_id first
    # If note not found, return 404
    db = get_db()
    row = await db.execute_one("SELECT n.id, p.chapter_id FROM pnm_notes n JOIN pnms p ON p.id = n.pnm_id WHERE n.id = $1", note_id)
    if not row:
        raise HTTPException(status_code=404, detail="Note not found")
    await chapter_service.verify_admin_access(current_user["user_id"], str(row["chapter_id"]))
    ok = await note_service.delete_note(note_id)
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to delete note")
    return APIResponse(success=True, message="Note deleted")

# Voting endpoints
@router.get("/chapters/{chapter_id}/voting-patterns")
async def get_voting_patterns(
    chapter_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Per-brother voting behaviour for the analytics panel.

    Admin-only: it attributes vote counts and a Supportive/Harsh label to named
    members, which is not something the whole chapter should be browsing.
    """
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    return await voting_service.get_voting_patterns(chapter_id)


@router.get("/chapters/{chapter_id}/round-summary")
async def get_round_summary(
    chapter_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Every round's per-PNM results in one response, for the analytics page.

    Same visibility as GET /rounds/{id}/results: any member of the chapter.
    """
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await voting_service.get_round_summary(chapter_id)


@router.get("/rounds", response_model=List[VotingRound])
async def get_rounds(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Get voting rounds for a chapter"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await voting_service.get_chapter_rounds(chapter_id)

@router.get("/rounds/active", response_model=Optional[VotingRoundWithDetails])
async def get_active_round(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Get active voting round for a chapter"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await voting_service.get_active_round(chapter_id)

@router.post("/rounds", response_model=VotingRound)
async def create_round(
    round_data: RoundCreate,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Create new voting round (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    round_obj = await voting_service.create_round(round_data, chapter_id)
    await audit.record(
        chapter_id, current_user["user_id"], "round.create",
        entity_type="voting_round", entity_id=round_obj.id,
        after={"type": round_obj.type.value, "pnm_count": len(round_data.selected_pnm_ids)},
    )
    return round_obj

@router.put("/rounds/{round_id}/end", response_model=APIResponse)
async def end_round(
    round_id: str,
    current_user: dict = Depends(get_current_user)
):
    """End voting round (admin only)"""
    round_obj = await voting_service.get_round(round_id)
    if not round_obj:
        raise HTTPException(status_code=404, detail="Round not found")
    
    await chapter_service.verify_admin_access(current_user["user_id"], round_obj.chapter_id)
    success = await voting_service.end_round(round_id)
    
    if not success:
        raise HTTPException(status_code=500, detail="Failed to end round")

    await audit.record(
        round_obj.chapter_id, current_user["user_id"], "round.end",
        entity_type="voting_round", entity_id=round_id,
    )

    return APIResponse(success=True, message="Round ended successfully")

# A vote is the hottest write in the app: a room of brothers sends one each, at
# the same moment, for every PNM. It used to be seven statements, each on its
# own pooled connection. This is one: the checks, the upsert and the new tallies.
# (The broadcast to the room is a second, separate read that runs after the
# voter has his answer; see _broadcast_vote.)
#
# The insert only happens when every check passes, so a refused vote writes
# nothing. A data-modifying CTE cannot be seen by the rest of its own statement,
# which is why the tallies count everyone else's votes and the caller adds this
# one. $4 (choice) and $5 (favorite) may be null: "keep what was there".
#
# timed_out: a session with a timer stops taking votes for the PNM on screen
# once the time is up (two seconds of grace for a tap already on its way).
VOTE_TIMER_GRACE_SECONDS = 2
VOTE_SQL = f"""
    WITH ctx AS (
        SELECT vr.status::text AS status,
               EXISTS (SELECT 1 FROM memberships m
                        WHERE m.chapter_id = vr.chapter_id AND m.user_id = $3::uuid) AS is_member,
               (EXISTS (SELECT 1 FROM round_pnms rp
                         WHERE rp.round_id = vr.id AND rp.pnm_id = $2::uuid)
                OR $2::text = ANY(vr.selected_pnm_ids::text[])) AS in_round,
               s.id AS session_id,
               COALESCE(s.locked, false) AS locked,
               COALESCE(
                   s.timer_seconds IS NOT NULL
                   AND s.current_pnm_started_at IS NOT NULL
                   AND s.current_pnm_id = $2::uuid
                   AND NOW() > s.current_pnm_started_at
                             + make_interval(secs => s.timer_seconds + {VOTE_TIMER_GRACE_SECONDS}),
                   false) AS timed_out
        FROM voting_rounds vr
        LEFT JOIN LATERAL (
            SELECT id, locked, timer_seconds, current_pnm_started_at, current_pnm_id
            FROM sessions
            WHERE round_id = vr.id AND ended_at IS NULL
            ORDER BY started_at DESC LIMIT 1
        ) s ON true
        WHERE vr.id = $1::uuid
    ),
    prev AS (
        SELECT value, favorite FROM votes
        WHERE round_id = $1::uuid AND pnm_id = $2::uuid AND voter_user_id = $3::uuid
    ),
    ins AS (
        INSERT INTO votes (round_id, pnm_id, voter_user_id, value, favorite)
        SELECT $1::uuid, $2::uuid, $3::uuid,
               COALESCE($4::text::vote_value, (SELECT value FROM prev), 'UNKNOWN'),
               COALESCE($5::boolean, (SELECT favorite FROM prev), false)
        FROM ctx
        WHERE ctx.status = 'ACTIVE' AND ctx.is_member AND ctx.in_round
          AND NOT ctx.locked AND NOT ctx.timed_out
        ON CONFLICT (round_id, pnm_id, voter_user_id)
        -- From the row itself, not from prev: a vote and a star sent together
        -- can both start before either is saved, and prev would miss the first.
        DO UPDATE SET value = COALESCE($4::text::vote_value, votes.value),
                      favorite = COALESCE($5::boolean, votes.favorite),
                      voted_at = NOW()
        RETURNING id, value::text AS value, favorite, voted_at
    ),
    others AS (
        SELECT COUNT(*) FILTER (WHERE value = 'YES') AS other_yes,
               COUNT(*) FILTER (WHERE value = 'NO') AS other_no,
               COUNT(*) FILTER (WHERE value = 'UNKNOWN') AS other_unknown,
               COUNT(*) FILTER (WHERE favorite) AS other_favorites
        FROM votes
        WHERE round_id = $1::uuid AND pnm_id = $2::uuid AND voter_user_id <> $3::uuid
    ),
    voters AS (
        SELECT COUNT(DISTINCT voter_user_id) AS other_voters
        FROM votes WHERE round_id = $1::uuid AND voter_user_id <> $3::uuid
    )
    SELECT ctx.status, ctx.is_member, ctx.in_round, ctx.session_id, ctx.locked, ctx.timed_out,
           ins.id AS vote_id, ins.value, ins.favorite, ins.voted_at,
           others.other_yes, others.other_no, others.other_unknown, others.other_favorites,
           voters.other_voters
    FROM ctx
    LEFT JOIN ins ON true
    CROSS JOIN others
    CROSS JOIN voters
"""

async def _broadcast_vote(session_id: str, round_id: str, pnm_id: str) -> None:
    """Tell the room the count moved, with tallies read after this vote committed.

    The tallies in the voter's own response come from the same statement as his
    vote, so they cannot see a vote that commits at the same instant. A room of
    brothers does exactly that. Counting again here, after the commit, means the
    last frame the room receives for a PNM always agrees with the database.
    """
    try:
        row = await get_db().execute_one("""
            SELECT COUNT(*) FILTER (WHERE pnm_id = $2::uuid AND value = 'YES') AS yes,
                   COUNT(*) FILTER (WHERE pnm_id = $2::uuid AND value = 'NO') AS no,
                   COUNT(*) FILTER (WHERE pnm_id = $2::uuid AND value = 'UNKNOWN') AS unknown,
                   COUNT(*) FILTER (WHERE pnm_id = $2::uuid AND favorite) AS favorites,
                   COUNT(DISTINCT voter_user_id) AS votes_collected
            FROM votes WHERE round_id = $1::uuid
        """, round_id, pnm_id)
        await ws_manager.broadcast_vote_cast(session_id, pnm_id, {
            "yes": row["yes"], "no": row["no"], "unknown": row["unknown"],
            "favorites": row["favorites"], "votes_collected": row["votes_collected"],
        })
    except Exception as exc:  # a failed broadcast must never fail or undo a vote
        logger.warning(f"vote_cast broadcast failed for session {session_id}: {exc}")


@router.post("/votes")
@limiter.limit(VOTE_RATE_LIMIT)
async def create_vote(
    request: Request,
    vote_data: Dict[str, Any],
    background_tasks: BackgroundTasks = None,
    current_user: dict = Depends(get_current_user)
):
    """Create a vote (YES/NO/UNKNOWN) for a PNM in a round, or update favorite status only"""
    round_id = vote_data.get("round_id")
    pnm_id = vote_data.get("pnm_id")
    choice = vote_data.get("choice")  # YES, NO, or UNKNOWN (optional if only updating favorite)
    # None means "leave the star as it is". It used to default to False, so
    # starring a PNM and then voting cleared the star.
    favorite = vote_data.get("favorite")

    if not round_id or not pnm_id:
        raise HTTPException(status_code=400, detail="round_id and pnm_id are required")
    if choice is not None and choice not in ("YES", "NO", "UNKNOWN"):
        raise HTTPException(status_code=400, detail="choice must be YES, NO, or UNKNOWN")
    if favorite is not None and not isinstance(favorite, bool):
        raise HTTPException(status_code=400, detail="favorite must be true or false")

    try:
        row = await get_db().execute_one(VOTE_SQL, str(round_id), str(pnm_id), current_user["user_id"], choice, favorite)
    except asyncpg.exceptions.DataError:
        raise HTTPException(status_code=400, detail="round_id and pnm_id must be ids")

    if not row:
        raise HTTPException(status_code=404, detail="Round not found")
    if not row["is_member"]:
        raise HTTPException(status_code=403, detail="Access denied: You are not a member of this chapter")
    if row["status"] != "ACTIVE":
        raise HTTPException(status_code=400, detail="Round is not active")
    if not row["in_round"]:
        raise HTTPException(status_code=400, detail="That PNM is not part of this round")
    if row["locked"]:
        raise HTTPException(status_code=409, detail="Voting is locked by the chair")
    if row["timed_out"]:
        raise HTTPException(status_code=409, detail="Time is up for this PNM")

    value = row["value"]
    is_favorite = bool(row["favorite"])
    tallies = {
        "yes": row["other_yes"] + (1 if value == "YES" else 0),
        "no": row["other_no"] + (1 if value == "NO" else 0),
        "unknown": row["other_unknown"] + (1 if value == "UNKNOWN" else 0),
        "favorites": row["other_favorites"] + (1 if is_favorite else 0),
    }

    # Open (non-session) voting has no session to broadcast to. The broadcast
    # runs after the response has gone out: one slow phone in the room must not
    # hold up this voter. (Called directly, with no request, it runs inline.)
    if row["session_id"]:
        broadcast = (str(row["session_id"]), str(round_id), str(pnm_id))
        if background_tasks is not None:
            background_tasks.add_task(_broadcast_vote, *broadcast)
        else:
            await _broadcast_vote(*broadcast)

    return {
        "id": str(row["vote_id"]),
        "round_id": str(round_id),
        "pnm_id": str(pnm_id),
        # Response key stays `voter_id` -- it is part of the API surface.
        "voter_id": str(current_user["user_id"]),
        "choice": value,
        "favorite": is_favorite,
        "created_at": row["voted_at"].isoformat() if row["voted_at"] else None,
        "tallies": tallies,
    }

@router.get("/rounds/{round_id}/results", response_model=List[PNMWithVotes])
async def get_round_results(
    round_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get voting results for a round"""
    round_obj = await voting_service.get_round(round_id)
    if not round_obj:
        raise HTTPException(status_code=404, detail="Round not found")
    
    await chapter_service.verify_membership(current_user["user_id"], round_obj.chapter_id)
    return await voting_service.get_round_results(round_id)

@router.post("/rounds/{round_id}/cutoff")
async def apply_round_cutoff(
    round_id: str,
    payload: CutoffRequest,
    current_user: dict = Depends(get_current_user)
):
    """Advance the top of a round into a new one (admin only).

    With dry_run the split is returned and nothing is written, which is what the
    confirmation dialog calls. Committing ends this round, creates the next one
    seeded with the advancing PNMs, and records the decision in `audit_log` --
    "who cut him" being the first question a chapter asks afterwards.
    """
    round_obj = await voting_service.get_round(round_id)
    if not round_obj:
        raise HTTPException(status_code=404, detail="Round not found")

    await chapter_service.verify_admin_access(current_user["user_id"], round_obj.chapter_id)

    result = await voting_service.apply_cutoff(
        round_id,
        mode=payload.mode.value,
        value=payload.value,
        next_round_type=payload.next_round_type.value,
        archive_cut=payload.archive_cut,
        dry_run=payload.dry_run,
    )

    if not payload.dry_run:
        await audit.record(
            round_obj.chapter_id, current_user["user_id"], "round.cutoff",
            entity_type="voting_round", entity_id=round_id,
            before={"mode": result["mode"], "value": result["value"]},
            after={
                "advanced_count": result["advanced_count"],
                "cut_count": result["cut_count"],
                "archived_count": result["archived_count"],
                "next_round_id": result["next_round_id"],
                "cut": [{"id": c["id"], "name": c["name"], "yes_percentage": c["yes_percentage"]}
                        for c in result["cut"]],
            },
        )

    return result

# Audit log
@router.get("/chapters/{chapter_id}/audit-log")
async def get_audit_log(
    chapter_id: str,
    limit: int = Query(100, ge=1, le=500),
    before: Optional[str] = Query(None, description="ISO timestamp; returns entries older than this"),
    action: Optional[str] = Query(None, description="Filter by action prefix, e.g. 'round.'"),
    current_user: dict = Depends(get_current_user)
):
    """Chapter audit trail (admin or exec)."""
    role = await chapter_service.get_user_role(chapter_id, current_user["user_id"])
    if role not in ("admin", "exec"):
        raise HTTPException(status_code=403, detail="Admin or exec role required")

    entries = await audit.list_entries(
        chapter_id, limit=limit, before=before, action_prefix=action
    )
    return {
        "entries": entries,
        "next_before": entries[-1]["created_at"].isoformat() if len(entries) == limit else None,
    }

# Event endpoints
@router.get("/events", response_model=List[Event])
async def get_events(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Get events for a chapter"""
    logger.info(f"Getting events for chapter_id={chapter_id}, user_id={current_user['user_id']}, email={current_user.get('email')}")
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    events = await event_service.get_chapter_events(chapter_id)
    logger.info(f"Found {len(events)} events for chapter_id={chapter_id}")
    return events

@router.post("/events", response_model=Event)
async def create_event(
    event_data: EventCreate,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Create new event (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    return await event_service.create_event(event_data, chapter_id)

@router.delete("/events/{event_id}", response_model=APIResponse)
async def delete_event(
    event_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Delete an event (admin only, soft delete)"""
    event = await event_service.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    
    await chapter_service.verify_admin_access(current_user["user_id"], event.chapter_id)
    success = await event_service.delete_event(event_id)
    
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete event")
    
    return APIResponse(success=True, message="Event deleted successfully")

@router.patch("/events/{event_id}", response_model=Event)
async def update_event(
    event_id: str,
    event_data: EventCreate,
    current_user: dict = Depends(get_current_user)
):
    """Update an event (admin only)"""
    event = await event_service.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    
    await chapter_service.verify_admin_access(current_user["user_id"], event.chapter_id)
    return await event_service.update_event(event_id, event_data)

@router.get("/events/{event_id}/attendance")
async def get_event_attendance(
    event_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get attendance list for an event"""
    event = await event_service.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    
    await chapter_service.verify_membership(current_user["user_id"], event.chapter_id)
    
    db = get_db()
    # event_attendance is keyed on (event_id, pnm_id) and has no surrogate id,
    # so `id` is synthesised the same way EventService.mark_attendance does.
    rows = await db.execute_query("""
        SELECT a.pnm_id, a.checked_in_at, a.checked_in_by_user_id, a.notes,
               p.name as pnm_name, p.photo_url as pnm_photo_url
        FROM event_attendance a
        JOIN pnms p ON p.id = a.pnm_id
        WHERE a.event_id = $1
        ORDER BY a.checked_in_at DESC
    """, event_id)

    return [
        {
            "id": f"{event_id}_{row['pnm_id']}",
            "pnm_id": str(row["pnm_id"]),
            "checked_in_at": row["checked_in_at"].isoformat() if row["checked_in_at"] else None,
            "checked_in_by": str(row["checked_in_by_user_id"]) if row["checked_in_by_user_id"] else None,
            "notes": row["notes"],
            "pnm_name": row["pnm_name"],
            "pnm_photo_url": row["pnm_photo_url"],
        }
        for row in rows
    ]

@router.post("/events/{event_id}/attendance", response_model=Attendance)
async def mark_attendance(
    event_id: str,
    attendance_data: AttendanceCreate,
    current_user: dict = Depends(get_current_user)
):
    """Mark PNM attendance at event"""
    event = await event_service.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    
    await chapter_service.verify_membership(current_user["user_id"], event.chapter_id)
    # The event in the path is the one that was authorised; the body does not
    # get to name a different one, and the PNM has to be this chapter's.
    attendance_data.event_id = event_id
    pnm = await pnm_service.get_pnm(attendance_data.pnm_id)
    if not pnm or str(pnm.chapter_id) != str(event.chapter_id):
        raise HTTPException(status_code=404, detail="PNM not found")
    return await event_service.mark_attendance(attendance_data, current_user["user_id"])

@router.post("/events/export")
async def export_attendance(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Export all event attendance as CSV (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    
    csv_content = await event_service.export_attendance_csv(chapter_id)
    
    from fastapi.responses import Response
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=attendance_export_{chapter_id}.csv"
        }
    )

# Tag management
@router.get("/tags")
async def list_tags(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await tag_service.list_tags(chapter_id)

@router.get("/tags/stats")
async def get_tag_statistics(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Get tag usage statistics (total tags, most used, tagged PNMs count)"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await tag_service.get_tag_statistics(chapter_id)

@router.post("/tags")
async def create_tag(
    payload: Dict[str, str],
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    label = payload.get("label")
    color = payload.get("color")
    if not label:
        raise HTTPException(status_code=400, detail="label required")
    return await tag_service.create_tag(chapter_id, label, color)

@router.put("/tags/{tag_id}")
async def update_tag(
    tag_id: str,
    payload: Dict[str, str],
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    label = payload.get("label")
    color = payload.get("color")
    if not label:
        raise HTTPException(status_code=400, detail="label required")
    return await tag_service.update_tag(tag_id, chapter_id, label, color)

@router.delete("/tags/{tag_id}", response_model=APIResponse)
async def delete_tag(
    tag_id: str,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    ok = await tag_service.delete_tag(tag_id, chapter_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Tag not found")
    return APIResponse(success=True, message="Tag deleted")

@router.post("/pnms/{pnm_id}/tags/{tag_id}", response_model=APIResponse)
async def add_tag_to_pnm(
    pnm_id: str,
    tag_id: str,
    current_user: dict = Depends(get_current_user)
):
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_admin_access(current_user["user_id"], pnm.chapter_id)
    if not await tag_service.add_tag_to_pnm(pnm_id, tag_id):
        raise HTTPException(status_code=404, detail="Tag not found")
    return APIResponse(success=True, message="Tag added")

@router.delete("/pnms/{pnm_id}/tags/{tag_id}", response_model=APIResponse)
async def remove_tag_from_pnm(
    pnm_id: str,
    tag_id: str,
    current_user: dict = Depends(get_current_user)
):
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_admin_access(current_user["user_id"], pnm.chapter_id)
    ok = await tag_service.remove_tag_from_pnm(pnm_id, tag_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Tag relation not found")
    return APIResponse(success=True, message="Tag removed")

# Questionnaires
@router.get("/questionnaires", response_model=List[Questionnaire])
async def get_questionnaires(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    return await questionnaire_service.list_questionnaires(chapter_id)

@router.post("/questionnaires", response_model=Questionnaire)
async def create_questionnaire(
    q: QuestionnaireCreate,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    return await questionnaire_service.create_questionnaire(chapter_id, q)

@router.put("/questionnaires/{questionnaire_id}", response_model=Questionnaire)
async def update_questionnaire(
    questionnaire_id: str,
    q: QuestionnaireCreate,
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Update questionnaire schema (admin only)"""
    await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
    
    # Verify questionnaire belongs to chapter
    db = get_db()
    questionnaire = await db.execute_one("""
        SELECT chapter_id FROM questionnaires WHERE id = $1
    """, questionnaire_id)
    
    if not questionnaire:
        raise HTTPException(status_code=404, detail="Questionnaire not found")
    
    if str(questionnaire["chapter_id"]) != chapter_id:
        raise HTTPException(status_code=403, detail="Questionnaire does not belong to this chapter")
    
    updated = await questionnaire_service.update_questionnaire(questionnaire_id, q)
    if not updated:
        raise HTTPException(status_code=404, detail="Questionnaire not found")
    
    return updated

@router.post("/pnms/{pnm_id}/answers", response_model=PNMAnswers)
async def save_pnm_answers(
    pnm_id: str,
    payload: PNMAnswersCreate,
    current_user: dict = Depends(get_current_user)
):
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    if payload.questionnaire_id:
        db = get_db()
        owner = await db.execute_one(
            "SELECT chapter_id FROM questionnaires WHERE id = $1", payload.questionnaire_id
        )
        if not owner or str(owner["chapter_id"]) != str(pnm.chapter_id):
            raise HTTPException(status_code=400, detail="That questionnaire belongs to another chapter")
    return await questionnaire_service.save_pnm_answers(pnm_id, payload)

# PNM-specific endpoints
@router.get("/pnms/{pnm_id}/attendance")
async def get_pnm_attendance(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get attendance history for a PNM"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    
    # Shape differs from the event-scoped roster above: the PNM detail page reads
    # event_name / event_date / status, not pnm_name / pnm_photo_url.
    db = get_db()
    rows = await db.execute_query("""
        SELECT a.pnm_id, a.event_id, a.checked_in_at, a.notes,
               e.name as event_name, e.date as event_date
        FROM event_attendance a
        JOIN events e ON e.id = a.event_id
        WHERE a.pnm_id = $1
        ORDER BY e.date DESC
    """, pnm_id)

    return [
        {
            "id": f"{row['event_id']}_{row['pnm_id']}",
            "event_id": str(row["event_id"]),
            "pnm_id": str(row["pnm_id"]),
            "event_name": row["event_name"],
            "event_date": row["event_date"].isoformat() if row["event_date"] else None,
            "checked_in_at": row["checked_in_at"].isoformat() if row["checked_in_at"] else None,
            "notes": row["notes"],
            "status": "Checked in" if row["checked_in_at"] else "Not checked in",
        }
        for row in rows
    ]

@router.get("/pnms/{pnm_id}/questionnaire")
async def get_pnm_questionnaire(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get questionnaire responses for a PNM"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    return await questionnaire_service.get_pnm_answers(pnm_id)

@router.get("/rounds/{round_id}/status")
async def get_round_status(
    round_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get real-time round status for voting page"""
    round_obj = await voting_service.get_round(round_id)
    if not round_obj:
        raise HTTPException(status_code=404, detail="Round not found")
    await chapter_service.verify_membership(current_user["user_id"], round_obj.chapter_id)
    
    db = get_db()
    
    votes_row = await db.execute_one("""
        SELECT COUNT(DISTINCT voter_user_id) as votes_collected
        FROM votes
        WHERE round_id = $1
    """, round_id)
    
    # Get total voters (members of chapter)
    members_row = await db.execute_one("""
        SELECT COUNT(*) as total_voters
        FROM memberships
        WHERE chapter_id = $1
    """, round_obj.chapter_id)
    
    # Server-authoritative countdown. Was a hardcoded 165 with a TODO beside it.
    # Derived from one server timestamp so every device in the room agrees --
    # forty phones each running their own interval would drift apart in a minute.
    timer_row = await db.execute_one("""
        SELECT timer_seconds, current_pnm_started_at
        FROM sessions
        WHERE round_id = $1 AND ended_at IS NULL
        ORDER BY started_at DESC LIMIT 1
    """, round_id)

    timer_remaining = None
    if timer_row and timer_row["timer_seconds"] and timer_row["current_pnm_started_at"]:
        elapsed = (datetime.now(timezone.utc) - timer_row["current_pnm_started_at"]).total_seconds()
        timer_remaining = max(0, int(timer_row["timer_seconds"] - elapsed))

    return {
        "round_id": round_id,
        "status": round_obj.status,
        "votes_collected": votes_row["votes_collected"] if votes_row else 0,
        "total_voters": members_row["total_voters"] if members_row else 0,
        "timer_seconds": timer_row["timer_seconds"] if timer_row else None,
        "timer_remaining": timer_remaining,
    }

# Open Voting endpoints
# The round behind the Open Voting tab: the newest active GENERAL round that no
# live session was ever attached to. Without the session check this picked up
# a live session's round, so a brother on the Open Voting tab could vote on any
# PNM in a session the chair was running, out of turn. Rounds created by "Make
# cuts" have no session and do qualify: voting on the survivors at your own
# pace is exactly what this tab is for.
OPEN_ROUND_SQL = """
    SELECT vr.id, vr.chapter_id, vr.type, vr.status, vr.room_code, vr.selected_pnm_ids,
           vr.started_at, vr.ended_at, vr.created_at
    FROM voting_rounds vr
    WHERE vr.chapter_id = $1 AND vr.type = 'GENERAL' AND vr.status = 'ACTIVE'
      AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.round_id = vr.id)
    ORDER BY vr.created_at DESC
    LIMIT 1
"""


@router.post("/rounds/open")
async def ensure_open_round(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Create or return existing open round for async voting"""
    user_id = current_user.get("user_id")
    logger.info(f"ensure_open_round called: user_id={user_id}, chapter_id={chapter_id}")
    
    try:
        # Opening a round is a chair action -- this previously only checked
        # membership, so any brother could create one.
        try:
            await chapter_service.verify_admin_access(user_id, chapter_id)
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error verifying admin access: {e}", exc_info=True)
            raise HTTPException(status_code=403, detail=f"Access denied: {str(e)}")
        
        try:
            db = get_db()
        except RuntimeError as e:
            logger.error(f"Database not initialized: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail="Database connection error")
        
        # Check if open round exists
        try:
            existing = await db.execute_one(OPEN_ROUND_SQL, chapter_id)
        except asyncpg.exceptions.PostgresError as e:
            logger.error(f"Database error checking for existing round: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
        except Exception as e:
            logger.error(f"Unexpected error checking for existing round: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")
        
        if existing:
            logger.info(f"Found existing open round: {existing['id']}")
            # Get PNM IDs from selected_pnm_ids array
            pnm_ids = [str(pnm_id) for pnm_id in (existing.get("selected_pnm_ids") or [])]
            
            return {
                "id": str(existing["id"]),
                "chapter_id": str(existing["chapter_id"]),
                "type": existing["type"],
                "status": existing["status"],
                "selected_pnm_ids": pnm_ids,
                "created_at": existing["created_at"].isoformat() if existing["created_at"] else None
            }
        
        # Create new open round
        logger.info(f"Creating new open round for chapter: {chapter_id}")
        try:
            # Generate room code
            room_code = voting_service._generate_room_code()
            
            # Everyone in formal rush, and only them. Prospects belong to the
            # pipeline board until someone converts them, and archived rows are
            # archived for a reason -- neither should turn up on a swipe card,
            # or pad the denominator every percentage in the round is read
            # against. Ordered so the round is stable across restarts.
            pnm_ids_row = await db.execute_query(
                """SELECT id FROM pnms
                   WHERE chapter_id = $1 AND archived = false AND stage <> 'prospect'
                   ORDER BY name""",
                chapter_id,
            )
            pnm_ids_array = [str(r["id"]) for r in pnm_ids_row] if pnm_ids_row else []
            
            round_row = await db.execute_one("""
                INSERT INTO voting_rounds (chapter_id, type, status, room_code, selected_pnm_ids, started_at)
                VALUES ($1, 'GENERAL', 'ACTIVE', $2, $3, NOW())
                RETURNING id, chapter_id, type, status, room_code, selected_pnm_ids, started_at, ended_at, created_at
            """, chapter_id, room_code, pnm_ids_array)
        except asyncpg.exceptions.PostgresError as e:
            logger.error(f"Database error creating round: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Database error creating round: {str(e)}")
        except Exception as e:
            logger.error(f"Unexpected error creating round: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Error creating round: {str(e)}")
        
        if not round_row:
            logger.error("Failed to create round - no row returned")
            raise HTTPException(status_code=500, detail="Failed to create voting round")
        
        round_id = str(round_row["id"])
        # round_pnms is what get_round_results and the CSV export filter on.
        await voting_service.set_round_pnms(round_id, pnm_ids_array)
        logger.info(f"Created round: {round_id} with {len(pnm_ids_array)} PNMs")
        
        return {
            "id": round_id,
            "chapter_id": str(round_row["chapter_id"]),
            "type": round_row["type"],
            "status": round_row["status"],
            "selected_pnm_ids": pnm_ids_array,
            "created_at": round_row["created_at"].isoformat() if round_row["created_at"] else None
        }
    
    except HTTPException:
        # Re-raise HTTP exceptions as-is
        raise
    except Exception as e:
        # Catch any other unexpected errors
        logger.error(f"Unexpected error in ensure_open_round: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

@router.get("/rounds/open/current")
async def get_next_unvoted_pnm(
    chapter_id: Optional[str] = Query(None, description="Chapter ID; defaults to the user's first chapter"),
    current_user: dict = Depends(get_current_user)
):
    """The next PNM this member has not voted on in the chapter's open round.

    Read-only, so any member can call it. Opening a round is POST /rounds/open
    and stays admin-only; the Open Voting tab used to call that on load, which
    is why it failed for every member.
    """
    db = get_db()

    if chapter_id:
        await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    else:
        membership = await db.execute_one("""
            SELECT chapter_id FROM memberships WHERE user_id = $1 LIMIT 1
        """, current_user["user_id"])
        if not membership:
            raise HTTPException(status_code=404, detail="User not in any chapter")
        chapter_id = str(membership["chapter_id"])

    round_row = await db.execute_one(OPEN_ROUND_SQL, chapter_id)

    if not round_row:
        is_admin = await db.execute_one(
            "SELECT 1 FROM memberships WHERE user_id = $1 AND chapter_id = $2 AND role = 'admin'",
            current_user["user_id"], chapter_id,
        )
        return {"round_id": None, "pnm": None, "no_round": True, "can_open": bool(is_admin)}
    
    round_id = str(round_row["id"])
    selected_pnm_ids = round_row.get("selected_pnm_ids") or []
    
    if not selected_pnm_ids:
        return {"round_id": round_id, "pnm": None, "no_pnms": True}
    
    # Find the first PNM this user hasn't voted on yet
    pnm_row = await db.execute_one("""
        SELECT p.id, p.name, p.major, p.hometown, p.year, p.photo_url,
               COALESCE(array_agg(DISTINCT t.label) FILTER (WHERE t.label IS NOT NULL), ARRAY[]::text[]) as tags,
               -- Coverage travels with the card so the voter learns he has
               -- never met this person *before* swiping, not afterwards.
               -- Subqueries, not joins: another one-to-many here would
               -- multiply rows against pnm_tags.
               (SELECT COUNT(DISTINCT c.user_id) FROM pnm_contacts c
                 WHERE c.pnm_id = p.id) AS met_count,
               EXISTS (SELECT 1 FROM pnm_contacts c
                        WHERE c.pnm_id = p.id AND c.user_id = $3::uuid) AS met_by_me
        FROM pnms p
        LEFT JOIN pnm_tags pt ON pt.pnm_id = p.id
        LEFT JOIN tags t ON t.id = pt.tag_id
        WHERE p.id = ANY($1::uuid[])
          AND NOT EXISTS (
            SELECT 1 FROM votes v
            WHERE v.round_id = $2
              AND v.pnm_id = p.id
              AND v.voter_user_id = $3
          )
        GROUP BY p.id, p.name, p.major, p.hometown, p.year, p.photo_url
        ORDER BY p.name
        LIMIT 1
    """, selected_pnm_ids, round_id, current_user["user_id"])

    if not pnm_row:
        # All PNMs have been voted on
        return {"round_id": round_id, "pnm": None, "all_voted": True}
    
    return {
        "round_id": round_id,
        "pnm": {
            "id": str(pnm_row["id"]),
            "name": pnm_row["name"],
            "major": pnm_row["major"] or "",
            "hometown": pnm_row["hometown"],
            "year": pnm_row["year"],
            "bio": None,
            "photo_url": pnm_row["photo_url"],
            "tags": list(pnm_row["tags"]) if pnm_row["tags"] else [],
            "met_count": int(pnm_row["met_count"] or 0),
            "met_by_me": bool(pnm_row["met_by_me"]),
        }
    }

# Live Session endpoints
@router.post("/sessions")
async def create_session(
    payload: Dict[str, Any],
    current_user: dict = Depends(get_current_user)
):
    """Create a live voting session (chair only)"""
    try:
        chapter_id = payload.get("chapter_id")
        if not chapter_id:
            raise HTTPException(status_code=400, detail="chapter_id required")

        # Both of these were accepted from the UI and silently discarded.
        raw_timer = payload.get("timer_seconds")
        timer_seconds = int(raw_timer) if raw_timer not in (None, "", 0) else None
        if timer_seconds is not None and timer_seconds < 10:
            raise HTTPException(status_code=400, detail="timer_seconds must be at least 10")
        anonymous = bool(payload.get("anonymous", False))
        
        await chapter_service.verify_admin_access(current_user["user_id"], chapter_id)
        
        db = get_db()
        
        # End any existing active sessions
        try:
            await db.execute_command("""
                UPDATE sessions SET ended_at = NOW()
                WHERE round_id IN (SELECT id FROM voting_rounds WHERE chapter_id = $1)
                  AND ended_at IS NULL
            """, chapter_id)
        except Exception as e:
            logger.warning(f"Error ending existing sessions: {e}")
            # Continue anyway
        
        # Create new round for this session.
        #
        # Everyone in formal rush, and only them. A live session that includes
        # prospects puts people the chapter has not actually rushed onto the
        # swipe card in front of the whole room, and archived rows drag the
        # count up with candidates nobody meant to consider. Ordered by name so
        # the running order is stable if the session has to be restarted.
        pnm_ids_row = await db.execute_query(
            """SELECT id FROM pnms
               WHERE chapter_id = $1 AND archived = false AND stage <> 'prospect'
               ORDER BY name""",
            chapter_id,
        )
        pnm_ids = [str(r["id"]) for r in pnm_ids_row] if pnm_ids_row else []

        if not pnm_ids:
            raise HTTPException(
                status_code=400,
                detail="No PNMs in formal rush for this chapter. Convert prospects on the pipeline board first.",
            )
        
        room_code = voting_service._generate_room_code()
        join_code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        
        # 'GENERAL' is the only round type a live session uses; the session
        # Session is identified by the linked session record, not the round type
        round_row = await db.execute_one("""
            INSERT INTO voting_rounds (chapter_id, type, status, room_code, selected_pnm_ids, started_at)
            VALUES ($1, 'GENERAL', 'ACTIVE', $2, $3, NOW())
            RETURNING id
        """, chapter_id, room_code, pnm_ids)
        
        if not round_row:
            raise HTTPException(status_code=500, detail="Failed to create voting round")
        
        round_id = str(round_row["id"])
        await voting_service.set_round_pnms(round_id, pnm_ids)

        # Set first PNM as current (first in the pnm_ids array)
        first_pnm_id = pnm_ids[0] if pnm_ids else None
        
        # Create session with first PNM set as current
        session_row = await db.execute_one("""
            INSERT INTO sessions (round_id, join_code, current_pnm_id, locked, started_at,
                                  timer_seconds, anonymous, current_pnm_started_at)
            VALUES ($1, $2, $3, false, NOW(), $4, $5, NOW())
            RETURNING id, round_id, join_code, current_pnm_id, locked, started_at,
                      timer_seconds, anonymous
        """, round_id, join_code, first_pnm_id, timer_seconds, anonymous)
        
        if not session_row:
            raise HTTPException(status_code=500, detail="Failed to create session")
        
        # Get votes collected (try new schema first, fallback to old)
        votes_row = await db.execute_one("""
            SELECT COUNT(DISTINCT voter_user_id) as votes_collected FROM votes WHERE round_id = $1
        """, round_id)
        
        members_row = await db.execute_one("""
            SELECT COUNT(*) as total_voters FROM memberships WHERE chapter_id = $1
        """, chapter_id)
        
        # Check if current user is admin/chair
        admin_check = await db.execute_one("""
            SELECT 1 FROM memberships
            WHERE user_id = $1 AND chapter_id = $2 AND role = 'admin'
        """, current_user["user_id"], chapter_id)
        is_chair = admin_check is not None
        
        return {
            "id": str(session_row["id"]),
            "round_id": round_id,
            "join_code": session_row["join_code"],
            "current_pnm_id": str(session_row["current_pnm_id"]) if session_row["current_pnm_id"] else None,
            "locked": session_row["locked"],
            "votes_collected": votes_row["votes_collected"] if votes_row else 0,
            "total_voters": members_row["total_voters"] if members_row else 0,
            "is_chair": is_chair,
            "timer_seconds": session_row["timer_seconds"],
            "anonymous": session_row["anonymous"],
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating session: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to create session: {str(e)}")

@router.post("/sessions/join")
async def join_session(
    payload: Dict[str, str],
    current_user: dict = Depends(get_current_user)
):
    """Join a live session with join code"""
    join_code = payload.get("join_code")
    if not join_code:
        raise HTTPException(status_code=400, detail="join_code required")
    
    db = get_db()
    
    session_row = await db.execute_one("""
        SELECT s.id, s.round_id, s.join_code, s.current_pnm_id, s.locked,
               s.timer_seconds, s.anonymous, s.current_pnm_started_at,
               vr.chapter_id, vr.selected_pnm_ids
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.join_code = $1 AND s.ended_at IS NULL
    """, join_code)
    
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found or expired")
    
    chapter_id = str(session_row["chapter_id"])
    round_id = str(session_row["round_id"])
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    
    # Get ordered PNM list from round
    pnm_ids = session_row.get("selected_pnm_ids") or []
    
    # Get current PNM details if exists
    current_pnm_id = str(session_row["current_pnm_id"]) if session_row["current_pnm_id"] else None
    current_pnm = None
    if current_pnm_id:
        pnm_row = await db.execute_one("""
            SELECT p.id, p.name, p.major, p.hometown, p.year, p.photo_url,
                   COALESCE(array_agg(DISTINCT t.label) FILTER (WHERE t.label IS NOT NULL), ARRAY[]::text[]) as tags
            FROM pnms p
            LEFT JOIN pnm_tags pt ON pt.pnm_id = p.id
            LEFT JOIN tags t ON t.id = pt.tag_id
            WHERE p.id = $1
            GROUP BY p.id, p.name, p.major, p.hometown, p.year, p.photo_url
        """, current_pnm_id)
        
        if pnm_row:
            current_pnm = {
                "id": str(pnm_row["id"]),
                "name": pnm_row["name"],
                "major": pnm_row["major"],
                "hometown": pnm_row["hometown"],
                "year": pnm_row["year"],
                "bio": None,
                "photo_url": pnm_row["photo_url"],
                "tags": list(pnm_row["tags"]) if pnm_row["tags"] else []
            }
    
    # Existing votes for this user in this round
    existing_votes = await db.execute_query("""
        SELECT pnm_id, value, favorite
        FROM votes
        WHERE round_id = $1 AND voter_user_id = $2
    """, round_id, current_user["user_id"])

    user_votes = {
        str(v["pnm_id"]): {
            "choice": v["value"],
            "favorite": v["favorite"]
        }
        for v in existing_votes
    }
    
    # Get stats (try voter_user_id first, fallback to voter_id for old schema)
    votes_row = await db.execute_one("""
        SELECT COUNT(DISTINCT voter_user_id) as votes_collected FROM votes WHERE round_id = $1
    """, round_id)
    
    members_row = await db.execute_one("""
        SELECT COUNT(*) as total_voters FROM memberships WHERE chapter_id = $1
    """, chapter_id)
    
    # Check if current user is admin/chair
    admin_check = await db.execute_one("""
        SELECT 1 FROM memberships
        WHERE user_id = $1 AND chapter_id = $2 AND role = 'admin'
    """, current_user["user_id"], chapter_id)
    is_chair = admin_check is not None
    
    return {
        "id": str(session_row["id"]),
        "round_id": round_id,
        "join_code": session_row["join_code"],
        "current_pnm_id": current_pnm_id,
        "current_pnm": current_pnm,
        "pnm_ids": [str(pid) for pid in pnm_ids],
        "locked": session_row["locked"],
        "votes_collected": votes_row["votes_collected"] if votes_row else 0,
        "total_voters": members_row["total_voters"] if members_row else 0,
        "is_chair": is_chair,
        "timer_seconds": session_row["timer_seconds"],
        "anonymous": session_row["anonymous"],
        # A voter always sees their own votes -- anonymity hides identities from
        # *other* members, which is enforced at the read boundary by
        # v_votes_public wherever cross-voter data is exposed.
        "user_votes": user_votes
    }

@router.get("/sessions/active")
async def get_active_session(
    current_user: dict = Depends(get_current_user)
):
    """Get user's active session"""
    db = get_db()
    
    # Get user's chapter
    membership = await db.execute_one("""
        SELECT chapter_id FROM memberships WHERE user_id = $1 LIMIT 1
    """, current_user["user_id"])
    
    if not membership:
        return None
    
    chapter_id = str(membership["chapter_id"])
    
    session_row = await db.execute_one("""
        SELECT s.id, s.round_id, s.join_code, s.current_pnm_id, s.locked,
               s.timer_seconds, s.anonymous
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE vr.chapter_id = $1 AND s.ended_at IS NULL
        ORDER BY s.started_at DESC LIMIT 1
    """, chapter_id)
    
    if not session_row:
        return None
    
    votes_row = await db.execute_one("""
        SELECT COUNT(DISTINCT voter_user_id) as votes_collected FROM votes WHERE round_id = $1
    """, str(session_row["round_id"]))


    members_row = await db.execute_one("""
        SELECT COUNT(*) as total_voters FROM memberships WHERE chapter_id = $1
    """, chapter_id)
    
    # Check if current user is admin/chair
    admin_check = await db.execute_one("""
        SELECT 1 FROM memberships
        WHERE user_id = $1 AND chapter_id = $2 AND role = 'admin'
    """, current_user["user_id"], chapter_id)
    is_chair = admin_check is not None
    
    return {
        "id": str(session_row["id"]),
        "round_id": str(session_row["round_id"]),
        "join_code": session_row["join_code"],
        "current_pnm_id": str(session_row["current_pnm_id"]) if session_row["current_pnm_id"] else None,
        "locked": session_row["locked"],
        "votes_collected": votes_row["votes_collected"] if votes_row else 0,
        "total_voters": members_row["total_voters"] if members_row else 0,
        "is_chair": is_chair,
        "timer_seconds": session_row["timer_seconds"],
        "anonymous": session_row["anonymous"],
    }

@router.post("/sessions/{session_id}/lock")
async def toggle_session_lock(
    session_id: str,
    payload: Dict[str, bool],
    current_user: dict = Depends(get_current_user)
):
    """Lock or unlock a session (chair only)"""
    db = get_db()
    
    # Get session and verify chair access
    session_row = await db.execute_one("""
        SELECT s.round_id, vr.chapter_id
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.id = $1
    """, session_id)
    
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found")
    
    await chapter_service.verify_admin_access(current_user["user_id"], str(session_row["chapter_id"]))
    
    locked = payload.get("locked", True)
    # Unlocking restarts the clock for the PNM on screen. Otherwise a chair who
    # reopens voting after the timer ran out would reopen nothing.
    await db.execute_command("""
        UPDATE sessions
        SET locked = $1,
            current_pnm_started_at = CASE WHEN $1 THEN current_pnm_started_at ELSE NOW() END
        WHERE id = $2
    """, locked, session_id)
    
    # Broadcast lock change via WebSocket
    await ws_manager.broadcast_lock_change(session_id, locked)
    
    return {"success": True, "locked": locked}

@router.post("/sessions/{session_id}/end")
async def end_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    """End a live session early (chair only).

    The same close-out `advance` performs when it runs off the end of the list,
    but callable at any point. Previously the only way out of a session was to
    advance through every remaining PNM, so a room that needed to stop -- running
    late, wrong round opened, taking a break -- had no way to do it from the
    interface.

    Votes already cast are left exactly as they are: ending the session closes
    the room, it does not discard the round.
    """
    db = get_db()

    session_row = await db.execute_one(
        """
        SELECT s.id, s.round_id, vr.chapter_id
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.id = $1 AND s.ended_at IS NULL
        """,
        session_id,
    )
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found or already ended")

    await chapter_service.verify_admin_access(current_user["user_id"], str(session_row["chapter_id"]))

    round_id = str(session_row["round_id"])
    await db.execute_command("UPDATE sessions SET ended_at = NOW() WHERE id = $1", session_id)
    await db.execute_command(
        "UPDATE voting_rounds SET status = 'ENDED', ended_at = NOW() WHERE id = $1", round_id
    )

    # Everyone still on the swipe card needs to be told, or they keep voting
    # into a session that is closed and get a 400 for their trouble.
    await ws_manager.broadcast_session_end(session_id, round_id)

    return {"success": True, "session_ended": True, "round_id": round_id}


@router.post("/sessions/{session_id}/advance")
async def advance_session(
    session_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Advance to next PNM in session (chair only)"""
    db = get_db()
    
    # Get session
    session_row = await db.execute_one("""
        SELECT s.id, s.round_id, s.current_pnm_id, vr.chapter_id, vr.selected_pnm_ids
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.id = $1 AND s.ended_at IS NULL
    """, session_id)
    
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found or ended")
    
    await chapter_service.verify_admin_access(current_user["user_id"], str(session_row["chapter_id"]))
    
    # Get all PNM IDs in order (convert to strings for comparison)
    pnm_ids = [str(pid) for pid in (session_row["selected_pnm_ids"] or [])]
    if not pnm_ids:
        raise HTTPException(status_code=400, detail="No PNMs in round")
    
    # Get current PNM ID
    current_id = str(session_row["current_pnm_id"]) if session_row["current_pnm_id"] else None
    
    # Find next PNM
    if current_id and current_id in pnm_ids:
        current_index = pnm_ids.index(current_id)
        next_index = current_index + 1
        if next_index >= len(pnm_ids):
            # Reached end - end the session and mark round as completed
            round_id = str(session_row["round_id"])
            await db.execute_command("""
                UPDATE sessions SET ended_at = NOW() WHERE id = $1
            """, session_id)
            await db.execute_command("""
                UPDATE voting_rounds SET status = 'ENDED', ended_at = NOW() WHERE id = $1
            """, round_id)

            # Broadcast session ended via WebSocket
            await ws_manager.broadcast_session_end(session_id, round_id)
            
            return {
                "success": True,
                "current_pnm_id": None,
                "session_ended": True,
                "round_id": round_id
            }
    else:
        # No current PNM or not in list - start with first
        next_index = 0
    
    next_pnm_id = pnm_ids[next_index]
    
    await db.execute_command("""
        UPDATE sessions SET current_pnm_id = $1, current_pnm_started_at = NOW()
        WHERE id = $2
    """, next_pnm_id, session_id)
    
    # Get PNM details for broadcast
    pnm_row = await db.execute_one("""
        SELECT p.id, p.name, p.major, p.hometown, p.year, p.photo_url,
               COALESCE(array_agg(DISTINCT t.label) FILTER (WHERE t.label IS NOT NULL), ARRAY[]::text[]) as tags
        FROM pnms p
        LEFT JOIN pnm_tags pt ON pt.pnm_id = p.id
        LEFT JOIN tags t ON t.id = pt.tag_id
        WHERE p.id = $1
        GROUP BY p.id, p.name, p.major, p.hometown, p.year, p.photo_url
    """, next_pnm_id)
    
    pnm_data = None
    if pnm_row:
        pnm_data = {
            "id": str(pnm_row["id"]),
            "name": pnm_row["name"],
            "major": pnm_row["major"],
            "hometown": pnm_row["hometown"],
            "year": pnm_row["year"],
            "photo_url": pnm_row["photo_url"],
            "tags": list(pnm_row["tags"]) if pnm_row["tags"] else []
        }

    # The clock restarts with each PNM. Without these two fields only the
    # chair's countdown reset; every voter's went stale.
    timer_row = await db.execute_one("SELECT timer_seconds FROM sessions WHERE id = $1", session_id)
    extra = {
        "timer_remaining": timer_row["timer_seconds"] if timer_row else None,
        "next_photo_url": await _next_photo_url(pnm_ids, next_pnm_id),
        "position": next_index + 1,
        "total": len(pnm_ids),
    }

    # Broadcast PNM advance via WebSocket
    await ws_manager.broadcast_pnm_advance(session_id, next_pnm_id, pnm_data, extra)
    
    return {"success": True, "current_pnm_id": next_pnm_id, "session_ended": False}

@router.get("/sessions/{session_id}/current")
async def get_session_current(
    session_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get current PNM for a session"""
    db = get_db()
    
    # Get session and verify access
    session_row = await db.execute_one("""
        SELECT s.id, s.round_id, s.current_pnm_id, s.locked, s.timer_seconds,
               s.current_pnm_started_at, vr.chapter_id, vr.selected_pnm_ids,
               (SELECT COUNT(*) FROM votes v
                 WHERE v.round_id = s.round_id AND v.pnm_id = s.current_pnm_id) AS current_votes,
               (SELECT COUNT(*) FROM memberships m
                 WHERE m.chapter_id = vr.chapter_id AND m.role <> 'observer') AS eligible_voters
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.id = $1 AND s.ended_at IS NULL
    """, session_id)
    
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found or expired")
    
    chapter_id = str(session_row["chapter_id"])
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)

    # The chair's progress bar is driven by this count. It arrives over the
    # websocket on every vote, but the 5s fallback poll is what runs whenever the
    # socket is down -- and without this the bar froze at its last websocket
    # value (or at session creation, if the socket never connected at all).
    voters_row = await db.execute_one("""
        SELECT COUNT(DISTINCT voter_user_id) as votes_collected
        FROM votes WHERE round_id = $1
    """, str(session_row["round_id"]))
    votes_collected = voters_row["votes_collected"] if voters_row else 0

    current_pnm_id = str(session_row["current_pnm_id"]) if session_row["current_pnm_id"] else None
    
    if not current_pnm_id:
        return {"pnm": None, "locked": session_row["locked"], "votes_collected": votes_collected}
    
    # Get PNM details with tags
    pnm_row = await db.execute_one("""
        SELECT p.id, p.name, p.major, p.hometown, p.year, p.photo_url,
               COALESCE(array_agg(DISTINCT t.label) FILTER (WHERE t.label IS NOT NULL), ARRAY[]::text[]) as tags
        FROM pnms p
        LEFT JOIN pnm_tags pt ON pt.pnm_id = p.id
        LEFT JOIN tags t ON t.id = pt.tag_id
        WHERE p.id = $1
        GROUP BY p.id, p.name, p.major, p.hometown, p.year, p.photo_url
    """, current_pnm_id)
    
    if not pnm_row:
        return {"pnm": None, "locked": session_row["locked"], "votes_collected": votes_collected}
    
    timer_remaining = None
    if session_row["timer_seconds"] and session_row["current_pnm_started_at"]:
        elapsed = (datetime.now(timezone.utc) - session_row["current_pnm_started_at"]).total_seconds()
        timer_remaining = max(0, int(session_row["timer_seconds"] - elapsed))

    order = [str(p) for p in (session_row["selected_pnm_ids"] or [])]
    position = order.index(current_pnm_id) if current_pnm_id in order else None

    return {
        # How many votes are in for the PNM on screen, out of how many members
        # could vote. The projector view shows this; it never shows the split.
        "current_votes": session_row["current_votes"],
        "eligible_voters": session_row["eligible_voters"],
        "position": position + 1 if position is not None else None,
        "total": len(order),
        # So each phone can fetch the next photo before the chair advances.
        "next_photo_url": await _next_photo_url(order, current_pnm_id),
        "pnm": {
            "id": str(pnm_row["id"]),
            "name": pnm_row["name"],
            "major": pnm_row["major"],
            "hometown": pnm_row["hometown"],
            "year": pnm_row["year"],
            "bio": None,
            "photo_url": pnm_row["photo_url"],
            "tags": list(pnm_row["tags"]) if pnm_row["tags"] else []
        },
        "locked": session_row["locked"],
        "timer_seconds": session_row["timer_seconds"],
        "timer_remaining": timer_remaining,
        "votes_collected": votes_collected,
    }

async def _next_photo_url(order: List[str], current_pnm_id: Optional[str]) -> Optional[str]:
    """Photo of whoever follows `current_pnm_id` in the running order, if any."""
    if not current_pnm_id or current_pnm_id not in order:
        return None
    index = order.index(current_pnm_id) + 1
    if index >= len(order):
        return None
    row = await get_db().execute_one("SELECT photo_url FROM pnms WHERE id = $1::uuid", order[index])
    return row["photo_url"] if row else None


@router.get("/sessions/{session_id}/waiting")
async def get_session_waiting(
    session_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Who has not voted on the PNM on screen yet (admin only).

    This is the chair's real question in the room: "who are we waiting on?".
    It says who has voted, never how. Observers cannot vote and are left out.
    """
    db = get_db()
    session_row = await db.execute_one("""
        SELECT s.round_id, s.current_pnm_id, vr.chapter_id
        FROM sessions s
        JOIN voting_rounds vr ON vr.id = s.round_id
        WHERE s.id = $1 AND s.ended_at IS NULL
    """, session_id)
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found or expired")
    await chapter_service.verify_admin_access(current_user["user_id"], str(session_row["chapter_id"]))

    if not session_row["current_pnm_id"]:
        return {"pnm_id": None, "voted": 0, "waiting": []}

    rows = await db.execute_query("""
        SELECT u.id, COALESCE(NULLIF(u.name, ''), u.email) AS name,
               EXISTS (SELECT 1 FROM votes v
                        WHERE v.round_id = $2 AND v.pnm_id = $3 AND v.voter_user_id = u.id) AS voted
        FROM memberships m
        JOIN users u ON u.id = m.user_id
        WHERE m.chapter_id = $1 AND m.role <> 'observer'
        ORDER BY lower(COALESCE(NULLIF(u.name, ''), u.email))
    """, session_row["chapter_id"], session_row["round_id"], session_row["current_pnm_id"])

    return {
        "pnm_id": str(session_row["current_pnm_id"]),
        "voted": sum(1 for r in rows if r["voted"]),
        "waiting": [{"id": str(r["id"]), "name": r["name"]} for r in rows if not r["voted"]],
    }


# ---------------------------------------------------------------------------
# Self check-in
#
# At a 150-person event one brother with a scanner is the bottleneck. Each
# event has a short code; a QR on a poster or a screen opens a public page
# carrying it, the PNM types his email, and he is checked in. No sign-in.
# ---------------------------------------------------------------------------

SELF_CHECKIN_RATE_LIMIT = os.getenv("RATE_LIMIT_SELF_CHECKIN", "120/minute")
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread off a poster


async def _event_with_code(event_id: str, code: str):
    """The active event this id and code name, or None. Wrong code and no such event look the same."""
    try:
        row = await get_db().execute_one("""
            SELECT e.id, e.chapter_id, e.name, e.date, e.check_in_code, c.name AS chapter_name
            FROM events e JOIN chapters c ON c.id = e.chapter_id
            WHERE e.id = $1::uuid AND e.is_active = true
        """, event_id)
    except asyncpg.exceptions.DataError:
        return None
    if not row or not row["check_in_code"]:
        return None
    # As bytes: compare_digest raises on text outside ASCII.
    if not secrets.compare_digest(
        str(row["check_in_code"]).upper().encode(), (code or "").strip().upper().encode()
    ):
        return None
    return row


@router.get("/events/{event_id}/self-check-in")
async def get_self_check_in(
    event_id: str,
    current_user: dict = Depends(get_current_user)
):
    """The link PNMs open to check themselves in. Gives the event a code if it has none."""
    event = await event_service.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    await chapter_service.verify_membership(current_user["user_id"], event.chapter_id)
    # This can write (it creates the code), and it hands out what the public
    # check-in needs, so the read-only account does not get it.
    if await chapter_service.get_user_role(event.chapter_id, current_user["user_id"]) == "observer":
        raise HTTPException(status_code=403, detail="Read-only accounts cannot open self check-in")

    code = event.check_in_code
    if not code:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        await get_db().execute_command(
            "UPDATE events SET check_in_code = $2 WHERE id = $1::uuid AND check_in_code IS NULL", event_id, code
        )
        row = await get_db().execute_one("SELECT check_in_code FROM events WHERE id = $1::uuid", event_id)
        code = row["check_in_code"]
    return {"code": code, "url": f"{public_site_url()}/checkin?e={event_id}&c={quote(code, safe='')}"}


@router.get("/events/{event_id}/self-check-in/qr.png")
async def get_self_check_in_qr(
    event_id: str,
    current_user: dict = Depends(get_current_user)
):
    """The same link as a QR code, for a poster or a screen at the door."""
    link = await get_self_check_in(event_id, current_user)

    import qrcode
    from io import BytesIO

    qr = qrcode.QRCode(version=1, box_size=12, border=4)
    qr.add_data(link["url"])
    qr.make(fit=True)
    buf = BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


class SelfCheckIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    email: str = Field(..., min_length=3, max_length=254)


@router.get("/public/events/{event_id}")
@limiter.limit(SELF_CHECKIN_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def public_event(request: Request, event_id: str, code: str = Query(..., max_length=32)):
    """What the self check-in page shows before the PNM types anything."""
    event = await _event_with_code(event_id, code)
    if not event:
        raise HTTPException(status_code=404, detail="This check-in link is not valid any more")
    return {
        "event_name": event["name"],
        "chapter_name": event["chapter_name"],
        "chapter_id": str(event["chapter_id"]),
        "date": event["date"].isoformat() if event["date"] else None,
    }


@router.post("/public/events/{event_id}/check-in")
@limiter.limit(SELF_CHECKIN_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def public_self_check_in(request: Request, event_id: str, payload: SelfCheckIn):
    """Check a PNM in by the email he signed up with. Needs the event's code."""
    event = await _event_with_code(event_id, payload.code)
    if not event:
        raise HTTPException(status_code=404, detail="This check-in link is not valid any more")

    db = get_db()
    pnm = await db.execute_one("""
        SELECT id, name FROM pnms
        WHERE chapter_id = $1 AND lower(email) = lower($2) AND archived = false
        ORDER BY created_at DESC LIMIT 1
    """, event["chapter_id"], payload.email.strip())
    if not pnm:
        # The page offers the sign-up form instead. Anyone holding the code is
        # standing at the event, so saying "not on the list" tells them little.
        raise HTTPException(status_code=404, detail="not_on_roster")

    inserted = await db.execute_one("""
        INSERT INTO event_attendance (event_id, pnm_id, checked_in_by_user_id, method)
        VALUES ($1, $2, NULL, 'SELF')
        ON CONFLICT (event_id, pnm_id) DO NOTHING
        RETURNING pnm_id
    """, event["id"], pnm["id"])
    return {
        "status": "checked_in" if inserted else "already_checked_in",
        "first_name": (pnm["name"] or "").split(" ")[0],
        "event_name": event["name"],
    }


# ---------------------------------------------------------------------------
# Messages to PNMs
#
# "Sports night, Thursday 7pm" to eighty people. The chapter picks PNMs on the
# roster and writes one message. If the server has SMTP configured it sends one
# email per PNM; if not, the same request with dry_run tells the page who would
# get it, and the page hands the list to the sender's own mail app.
# ---------------------------------------------------------------------------

MAX_MESSAGE_RECIPIENTS = 500


class PnmMessage(BaseModel):
    pnm_ids: List[str] = Field(..., min_length=1, max_length=MAX_MESSAGE_RECIPIENTS)
    subject: str = Field("", max_length=200)
    message: str = Field("", max_length=5000)
    # True: say who would receive it and send nothing.
    dry_run: bool = False


@router.post("/chapters/{chapter_id}/pnm-messages")
@limiter.limit(AUTH_RATE_LIMIT)
async def message_pnms(
    request: Request,
    chapter_id: str,
    payload: PnmMessage,
    current_user: dict = Depends(get_current_user)
):
    """Email a set of this chapter's PNMs (admin or exec)."""
    role = await chapter_service.get_user_role(chapter_id, current_user["user_id"])
    if role not in ("admin", "exec"):
        raise HTTPException(status_code=403, detail="Admin or exec role required")

    db = get_db()
    try:
        rows = await db.execute_query("""
            SELECT id, name, email FROM pnms
            WHERE chapter_id = $1::uuid AND id = ANY($2::uuid[]) AND archived = false
            ORDER BY name
        """, chapter_id, list(dict.fromkeys(payload.pnm_ids)))
    except asyncpg.exceptions.DataError:
        raise HTTPException(status_code=400, detail="pnm_ids must be PNM ids")

    seen, emails, invalid = set(), [], 0
    for r in rows:
        address = (r["email"] or "").strip()
        if not address:
            continue
        # The public form takes any text as an email. Anything but one plain
        # address is left out, so one record can never reach several people.
        if not email_sender.is_single_address(address):
            invalid += 1
        elif address.lower() not in seen:
            seen.add(address.lower())
            emails.append(address)
    summary = {
        "recipients": len(emails),
        "without_email": sum(1 for r in rows if not (r["email"] or "").strip()) + invalid,
        "not_found": len(set(payload.pnm_ids)) - len(rows),
        "email_configured": email_sender.is_configured(),
    }

    if payload.dry_run:
        return {**summary, "emails": emails, "sent": 0}

    if not payload.subject.strip() or not payload.message.strip():
        raise HTTPException(status_code=400, detail="A subject and a message are both required")
    if not emails:
        raise HTTPException(status_code=400, detail="None of those PNMs has an email address")
    if not email_sender.is_configured():
        raise HTTPException(
            status_code=503,
            detail="This server is not set up to send email. Use your own mail app instead.",
        )

    chapter = await db.execute_one("SELECT name FROM chapters WHERE id = $1::uuid", chapter_id)
    sent, failed = await email_sender.send_individually(
        emails, payload.subject.strip(), payload.message.strip(),
        reply_to=current_user.get("email"),
        sender_name=chapter["name"] if chapter else None,
    )
    await audit.record(
        chapter_id, current_user["user_id"], "pnm.message",
        entity_type="chapter", entity_id=chapter_id,
        after={"subject": payload.subject.strip(), "recipients": len(emails), "sent": sent, "failed": len(failed)},
    )
    return {**summary, "sent": sent, "failed": len(failed)}


# Unified export endpoint
@router.get("/export/csv")
async def export_csv_unified(
    entity: str = Query(..., description="Entity type: pnms or results"),
    chapter_id: Optional[str] = Query(None),
    roundId: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user)
):
    """Unified CSV export endpoint"""
    if entity == "pnms":
        if not chapter_id:
            raise HTTPException(status_code=400, detail="chapter_id required for pnms export")
        await chapter_service.verify_membership(current_user["user_id"], chapter_id)
        csv_text = await export_service.export_pnms_csv(chapter_id)
        filename = f"pnms_{chapter_id}.csv"
    elif entity == "results":
        if not roundId:
            raise HTTPException(status_code=400, detail="roundId required for results export")
        round_obj = await voting_service.get_round(roundId)
        if not round_obj:
            raise HTTPException(status_code=404, detail="Round not found")
        await chapter_service.verify_membership(current_user["user_id"], round_obj.chapter_id)
        csv_text = await export_service.export_round_csv(roundId)
        filename = f"results_{roundId}.csv"
    else:
        raise HTTPException(status_code=400, detail="Invalid entity type")
    
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )

# PNM share card endpoint
@router.get("/pnms/{pnm_id}/share-card")
async def get_pnm_share_card(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get shareable PNM card graphic"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    url = await export_service.generate_pnm_card(pnm_id)
    return {"url": url}

# Export endpoints
@router.get("/exports/pnms.csv")
async def export_pnms_csv(
    chapter_id: str = Query(..., description="Chapter ID"),
    current_user: dict = Depends(get_current_user)
):
    """Export PNMs CSV for a chapter"""
    await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    csv_text = await export_service.export_pnms_csv(chapter_id)
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="pnms_{chapter_id}.csv"'}
    )

@router.get("/exports/rounds/{round_id}.csv")
async def export_round_csv(
    round_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Export round results CSV"""
    round_obj = await voting_service.get_round(round_id)
    if not round_obj:
        raise HTTPException(status_code=404, detail="Round not found")
    await chapter_service.verify_membership(current_user["user_id"], round_obj.chapter_id)
    csv_text = await export_service.export_round_csv(round_id)
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="round_{round_id}.csv"'}
    )

# Back-compat path for current frontend
@router.get("/rounds/{round_id}/export")
async def export_round_csv_compat(
    round_id: str,
    current_user: dict = Depends(get_current_user)
):
    return await export_round_csv(round_id, current_user)

@router.post("/exports/pnm-card/{pnm_id}")
async def generate_pnm_card(
    pnm_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Generate a PNM card and return its URL"""
    pnm = await pnm_service.get_pnm(pnm_id)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    await chapter_service.verify_membership(current_user["user_id"], pnm.chapter_id)
    url = await export_service.generate_pnm_card(pnm_id)
    return {"url": url}

@router.post("/exports/pnm-cards/bulk")
async def generate_pnm_cards_bulk(
    payload: Dict[str, Any],
    current_user: dict = Depends(get_current_user)
):
    """Generate images for multiple PNMs and return ZIP file URL"""
    chapter_id = payload.get("chapter_id")
    pnm_ids = payload.get("pnm_ids")
    
    if not chapter_id and not pnm_ids:
        raise HTTPException(status_code=400, detail="Either chapter_id or pnm_ids required")
    
    # Verify access. Every requested PNM is checked, whether or not a
    # chapter_id came with the list.
    if chapter_id:
        await chapter_service.verify_membership(current_user["user_id"], chapter_id)
    if pnm_ids:
        try:
            owners = await get_db().execute_query(
                "SELECT id, chapter_id FROM pnms WHERE id = ANY($1::uuid[])", list(pnm_ids)
            )
        except asyncpg.exceptions.DataError:
            raise HTTPException(status_code=400, detail="pnm_ids must be PNM ids")
        if len(owners) != len(set(str(p) for p in pnm_ids)):
            raise HTTPException(status_code=404, detail="PNM not found")
        owner_chapters = {str(o["chapter_id"]) for o in owners}
        if chapter_id and owner_chapters != {str(chapter_id)}:
            raise HTTPException(status_code=404, detail="PNM not found")
        for owner_chapter in owner_chapters:
            await chapter_service.verify_membership(current_user["user_id"], owner_chapter)
    
    url = await export_service.generate_pnm_cards_bulk(chapter_id=chapter_id, pnm_ids=pnm_ids)
    return {"url": url, "message": "Bulk export completed successfully"}

# Health check
@router.get("/health")
async def health_check():
    """API health check"""
    return {"status": "healthy", "version": "2.0.0"}

# QR Code Public Endpoints (No Auth)
@router.get("/qr.png")
@limiter.limit(AUTH_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def get_qr_image(request: Request, email: str = Query(..., description="PNM Email")):
    """Get PNM QR code image by email (public for email clients)"""
    pnm = await pnm_service.get_pnm_by_email(email)
    if not pnm:
        raise HTTPException(status_code=404, detail="PNM not found")
    
    qr_bytes = pnm_service.get_qr_bytes(pnm.id)
    return Response(content=qr_bytes, media_type="image/png")

@router.get("/qr")
@limiter.limit(AUTH_RATE_LIMIT, key_func=get_ip_rate_limit_key)
async def get_qr_page(request: Request, email: str = Query(..., description="PNM Email")):
    """Get PNM QR code page by email (public backup link)"""
    pnm = await pnm_service.get_pnm_by_email(email)
    if not pnm:
        return HTMLResponse(content="<h1>PNM not found</h1>", status_code=404)
        
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Your Access Code</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {{ font-family: -apple-system, system-ui, sans-serif; display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100vh; margin: 0; background-color: #f5f5f5; }}
            .card {{ background: white; padding: 2rem; border-radius: 1rem; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1); text-align: center; max-width: 90%; width: 320px; }}
            h1 {{ margin: 0 0 1rem 0; color: #111827; font-size: 1.5rem; }}
            p {{ color: #4b5563; margin-bottom: 2rem; }}
            img {{ display: block; margin: 0 auto; width: 260px; height: 260px; }}
        </style>
    </head>
    <body>
        <div class="card">
            <h1>{html.escape(pnm.name or "")}</h1>
            <p>Scan to check in</p>
            <img src="/api/qr.png?email={quote(email, safe='')}" alt="QR Code" />
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)