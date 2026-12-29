"""
Pydantic models for API requests and responses.
"""

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


# HD Radio (NRSC-5) FM-band limits in MHz
HD_MIN_MHZ = 87.5
HD_MAX_MHZ = 108.0


class Modulation(str, Enum):
    FM = "fm"
    AM = "am"
    WFM = "wfm"  # Wideband FM (broadcast)
    NFM = "nfm"  # Narrowband FM


class PlaybackState(str, Enum):
    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"
    BUFFERING = "buffering"


class SpeakerType(str, Enum):
    CHROMECAST = "chromecast"


class StationType(str, Enum):
    FM = "fm"
    HD = "hd"  # HD Radio (NRSC-5) digital subchannel on an FM frequency


class RadioMode(str, Enum):
    FM = "fm"
    HD = "hd"
    IDLE = "idle"


# Station models
class StationBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    station_type: StationType = StationType.FM
    image_url: Optional[str] = Field(None, description="URL to station logo/artwork")
    # FM fields (required if station_type == FM)
    frequency: Optional[float] = Field(None, ge=24.0, le=1766.0, description="Frequency in MHz")
    modulation: Optional[Modulation] = Modulation.WFM
    # HD Radio fields (required if station_type == HD; frequency is shared with FM)
    hd_program: Optional[int] = Field(
        None, ge=0, le=3, description="HD Radio program: 0=HD1 (main), 1=HD2, 2=HD3, 3=HD4"
    )

    @model_validator(mode="after")
    def validate_station_fields(self):
        if self.station_type == StationType.HD:
            if self.frequency is None:
                raise ValueError("frequency is required for HD Radio stations")
            if not (HD_MIN_MHZ <= self.frequency <= HD_MAX_MHZ):
                raise ValueError(
                    f"HD Radio frequency must be between {HD_MIN_MHZ} and {HD_MAX_MHZ} MHz"
                )
            if self.hd_program is None:
                self.hd_program = 0
        elif self.station_type == StationType.FM:
            if self.frequency is None:
                raise ValueError("frequency is required for FM stations")
        return self


class StationCreate(StationBase):
    pass


class StationUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    station_type: Optional[StationType] = None
    image_url: Optional[str] = None
    # FM fields
    frequency: Optional[float] = Field(None, ge=24.0, le=1766.0)
    modulation: Optional[Modulation] = None
    # HD Radio fields
    hd_program: Optional[int] = Field(None, ge=0, le=3)


class Station(StationBase):
    id: str


# Device models
class ChromecastDevice(BaseModel):
    id: str
    name: str
    model: str
    ip_address: str
    port: int
    volume: float = Field(..., ge=0.0, le=1.0)
    is_muted: bool
    is_idle: bool


# Unified speaker model for the frontend
class Speaker(BaseModel):
    id: str
    name: str
    type: SpeakerType
    model: str
    ip_address: str
    volume: float = Field(..., ge=0.0, le=1.0)
    is_available: bool  # not idle for Chromecast


class VolumeRequest(BaseModel):
    volume: float = Field(..., ge=0.0, le=1.0, description="Volume level 0.0-1.0")


class MuteRequest(BaseModel):
    muted: bool


# Tuner models
class TuneRequest(BaseModel):
    frequency: float = Field(..., ge=24.0, le=1766.0, description="Frequency in MHz")
    modulation: Modulation = Modulation.WFM
    gain: Optional[float] = Field(None, description="Gain in dB, None for auto")
    squelch: Optional[int] = Field(None, ge=0, le=100, description="Squelch level")


class TunerStatus(BaseModel):
    frequency: Optional[float]
    modulation: Optional[Modulation]
    gain: Optional[float]
    squelch: Optional[int]
    is_running: bool


# Playback models
class PlaybackStartRequest(BaseModel):
    device_id: str
    station_id: Optional[str] = None  # If provided, tune to station first
    # FM parameters
    frequency: Optional[float] = None  # Direct frequency for FM
    modulation: Modulation = Modulation.WFM
    # HD Radio parameters (uses `frequency` for the carrier)
    hd_program: Optional[int] = Field(None, ge=0, le=3)  # 0=HD1 ... 3=HD4


class PlaybackStatus(BaseModel):
    state: PlaybackState
    radio_mode: RadioMode = RadioMode.IDLE
    device_id: Optional[str]
    device_name: Optional[str]
    # FM fields
    frequency: Optional[float] = None
    modulation: Optional[Modulation] = None
    # HD Radio fields (frequency above is shared)
    hd_program: Optional[int] = None
    stream_url: Optional[str] = None


# HD Radio (NRSC-5) models
class HdTuneRequest(BaseModel):
    frequency: float = Field(..., ge=HD_MIN_MHZ, le=HD_MAX_MHZ, description="FM carrier in MHz")
    program: int = Field(0, ge=0, le=3, description="HD program: 0=HD1 ... 3=HD4")
    gain: Optional[float] = Field(None, description="Tuner gain in dB, None for automatic")


class HdProbeRequest(BaseModel):
    frequency: float = Field(..., ge=HD_MIN_MHZ, le=HD_MAX_MHZ, description="FM carrier in MHz")


class HdProgram(BaseModel):
    program: int = Field(..., ge=0, le=3, description="HD program index (0=HD1)")
    name: str = Field(..., description="Suggested display name, e.g. 'KXYZ HD2'")
    program_type: Optional[str] = Field(None, description="Program type / genre if broadcast")
    frequency: float = Field(..., description="FM carrier in MHz")


class HdProbeResult(BaseModel):
    frequency: float
    synchronized: bool = False
    station_name: Optional[str] = None
    slogan: Optional[str] = None
    programs: List[HdProgram] = []
    error: Optional[str] = None


class HdStatus(BaseModel):
    frequency: Optional[float] = None
    program: Optional[int] = None
    station_name: Optional[str] = None
    synchronized: bool = False
    is_running: bool = False


class HdSignalQuality(BaseModel):
    """Signal quality derived from nrsc5's MER/BER output."""
    snr: Optional[float] = Field(None, description="Average MER (lower/upper sideband) in dB")
    quality: Optional[int] = Field(None, ge=0, le=100, description="0-100 score derived from MER")
    ber: Optional[float] = Field(None, description="Bit error rate")


class HdAudioInfo(BaseModel):
    mode: Optional[str] = Field(None, description="Audio mode (HD Radio audio is stereo)")
    bitrate: Optional[int] = Field(None, description="Audio bitrate in kbps")
    sample_rate: Optional[int] = Field(None, description="Sample rate in Hz")


class HdMetadata(BaseModel):
    """Real-time HD Radio metadata (station info, ID3 track data, artwork, signal)."""
    frequency: Optional[float] = None
    program: Optional[int] = Field(None, description="HD program index (0=HD1)")
    station_name: Optional[str] = None
    slogan: Optional[str] = None
    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    genre: Optional[str] = None
    now_playing: Optional[str] = Field(None, description="'Artist - Title' convenience string")
    image: Optional[str] = Field(None, description="Base64-encoded cover art / station logo")
    image_content_type: Optional[str] = None
    signal: Optional[HdSignalQuality] = None
    audio: Optional[HdAudioInfo] = None
    synchronized: bool = False
    is_playing: bool = False
