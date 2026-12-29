"""
HD Radio (NRSC-5) API router.
"""

from typing import List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response

from app.models import (
    HdMetadata,
    HdProbeRequest,
    HdProbeResult,
    HdStatus,
    HdTuneRequest,
)
from app.services.source_control import release_other_sources
from app.services.tuner_lock import TunerMode

router = APIRouter()


@router.post("/tune")
async def tune_hd(
    tune_req: HdTuneRequest,
    request: Request,
    x_client_id: Optional[str] = Header(default="frontend", alias="X-Client-ID"),
    x_force_takeover: Optional[bool] = Header(default=False, alias="X-Force-Takeover"),
):
    """
    Tune to an HD Radio station.

    HD Radio acquisition is slow (usually 5-15 s), so this call can take up to ~35 s.

    Headers:
        X-Client-ID: Identifier for this client (default: "frontend")
        X-Force-Takeover: If true, forcibly take over from another client
    """
    tuner_lock = request.app.state.tuner_lock
    hd_service = request.app.state.hd_service

    success, result = await tuner_lock.acquire(
        client_id=x_client_id,
        mode=TunerMode.HD,
        force=x_force_takeover,
    )
    if not success:
        raise HTTPException(status_code=409, detail=f"Tuner conflict: {result}")
    session_id = result

    await release_other_sources(request.app.state, keep="hd")

    tune_success = await hd_service.tune(
        frequency=tune_req.frequency,
        program=tune_req.program,
        gain=tune_req.gain,
    )
    if not tune_success:
        await tuner_lock.release(x_client_id, session_id)
        raise HTTPException(
            status_code=500,
            detail=hd_service.last_error
            or f"Failed to tune HD Radio {tune_req.frequency} MHz HD{tune_req.program + 1}",
        )

    status = hd_service.get_status()
    return {
        "success": True,
        "frequency": tune_req.frequency,
        "program": tune_req.program,
        "station_name": status.station_name,
        "session_id": session_id,
    }


@router.post("/probe", response_model=HdProbeResult)
async def probe_hd(
    probe_req: HdProbeRequest,
    request: Request,
    x_client_id: Optional[str] = Header(default="frontend", alias="X-Client-ID"),
):
    """
    Briefly tune to a frequency and report which HD programs it carries.

    nrsc5 cannot scan the band, so enter the frequency of an FM station you know
    broadcasts HD Radio. Takes up to ~35 s. Any current HD playback is restored.
    """
    tuner_lock = request.app.state.tuner_lock
    hd_service = request.app.state.hd_service

    # Don't kill FM/DAB+ playback for a probe - the dongle can't do both.
    if request.app.state.tuner_service.is_running or request.app.state.dab_service.is_running:
        raise HTTPException(
            status_code=409,
            detail="The tuner is busy with FM or DAB+ playback. Stop playback before probing.",
        )

    success, result = await tuner_lock.acquire(client_id=x_client_id, mode=TunerMode.HD)
    if not success:
        raise HTTPException(status_code=409, detail=f"Tuner conflict: {result}")
    session_id = result

    probe_result = await hd_service.probe(probe_req.frequency)

    if not hd_service.is_running:
        await tuner_lock.release(x_client_id, session_id)

    return probe_result


@router.get("/status", response_model=HdStatus)
async def get_hd_status(request: Request):
    """Get current HD Radio tuner status."""
    return request.app.state.hd_service.get_status()


@router.post("/stop")
async def stop_hd(
    request: Request,
    x_client_id: Optional[str] = Header(default="frontend", alias="X-Client-ID"),
):
    """Stop HD Radio playback and release the lock."""
    await request.app.state.hd_service.stop()
    await request.app.state.tuner_lock.release(x_client_id)
    return {"success": True, "message": "HD Radio stopped"}


@router.get("/metadata", response_model=HdMetadata)
async def get_hd_metadata(request: Request):
    """
    Get current HD Radio metadata.

    Includes station name/slogan, ID3 track info (title, artist, album, genre),
    a convenience `now_playing` string, signal quality (MER/BER) and, if
    HD_ARTWORK is enabled, base64 cover art. Poll every 5 s while playing.
    """
    return await request.app.state.hd_service.get_metadata()


@router.get("/slide")
async def get_current_slide(request: Request):
    """
    Get the current HD Radio artwork image (cover art or station logo).

    Returns 204 No Content if no artwork is available (artwork requires HD_ARTWORK=true).
    """
    data, mime = request.app.state.hd_service.get_artwork_bytes()
    if not data:
        return Response(status_code=204)
    return Response(
        content=data,
        media_type=mime or "image/jpeg",
        headers={"Cache-Control": "no-cache, max-age=0"},
    )


@router.get("/debug/log", response_model=List[str])
async def get_hd_debug_log(request: Request, limit: int = 100):
    """Debug: the most recent raw nrsc5 log lines (to check metadata parsing)."""
    return request.app.state.hd_service.get_debug_log(max(1, min(limit, 300)))
