from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class PieceIn(BaseModel):
    recording_id: int
    in_frame: int = Field(ge=0, description="absolute timecode-space frame, inclusive")
    out_frame: int = Field(ge=1, description="absolute timecode-space frame, EXCLUSIVE")


HEX = r"^#[0-9a-fA-F]{6}$"


class TextLine(BaseModel):
    text: str = Field(default="", max_length=160)
    color: str = Field(default="#ffffff", pattern=HEX)
    size: float = Field(default=1.0, ge=0.4, le=3.0)          # relative to the other lines


class StackIn(BaseModel):
    """Stacked 9:16 layout: the main range of the export is clip A (top band); clip B (bottom band) is one range of one recording.
    The explanation text row sits between them. Band heights are percentages of the 1920 px height; the bottom band gets the rest."""
    layout: str = Field(default="vertical", pattern="^(vertical|side)$")     # vertical: 9:16 top/text/bottom.  side: 16:9, clip(s) left + text pane right
    clip_b: Optional[PieceIn] = None             # required for the vertical layout; in the side layout it is the optional second (bottom) clip
    pane: str = Field(default="right", pattern="^(left|right)$")      # side layout: which side the text pane is on
    left_pct: float = Field(default=56, ge=30, le=80)         # side layout: width of the clip area, % of 1920 (whichever side it is on)
    split_pct: float = Field(default=50, ge=20, le=80)        # side layout with two clips: height of the top clip, % of 1080
    top_pct: float = Field(default=34, ge=10, le=75)
    text_pct: float = Field(default=12, ge=4, le=45)
    top_fit: str = Field(default="fit", pattern="^(fit|fill)$")
    top_x: float = Field(default=0.5, ge=0, le=1)
    top_y: float = Field(default=0.5, ge=0, le=1)
    top_inset: float = Field(default=0, ge=0, le=20)             # Fit only: % of the row height kept free around the clip so the blur shows
    bottom_fit: str = Field(default="fit", pattern="^(fit|fill)$")
    bottom_x: float = Field(default=0.5, ge=0, le=1)
    bottom_y: float = Field(default=0.5, ge=0, le=1)
    bottom_inset: float = Field(default=0, ge=0, le=20)
    audio: str = Field(default="a", pattern="^(a|b|mix)$")
    mix_b_gain: float = Field(default=0.7, ge=0, le=2)
    text: str = Field(default="", max_length=400)               # plain text, used when text_lines is empty
    text_lines: List[TextLine] = Field(default_factory=list, max_length=10)     # per-line colour and size; wins over `text`
    text_align: str = Field(default="center", pattern="^(left|center|right)$")
    text_color: str = Field(default="#ffffff", pattern=HEX)
    bg_color: str = Field(default="#5b2fd1", pattern=HEX)
    bg_color2: Optional[str] = Field(default=None, pattern=HEX)


    @model_validator(mode="after")
    def _needs_b(self):
        if self.layout == "vertical" and self.clip_b is None:
            raise ValueError("the stacked 9:16 layout needs a bottom clip (clip_b)")
        return self


class ExportIn(BaseModel):
    """One range (anchor_recording_id + in_frame + out_frame) or several pieces joined in the order given."""
    anchor_recording_id: Optional[int] = None
    in_frame: Optional[int] = Field(default=None, ge=0, description="absolute timecode-space frame, inclusive")
    out_frame: Optional[int] = Field(default=None, ge=1, description="absolute timecode-space frame, EXCLUSIVE")
    pieces: Optional[List[PieceIn]] = Field(default=None, max_length=50)
    preset: str = Field(pattern="^(landscape|vertical|square)$")
    crop_pos: float = Field(default=0.5, ge=0, le=1)
    name: Optional[str] = Field(default=None, max_length=200)
    title: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=5000)
    branding_template_id: Optional[int] = None       # None = no branding (the default)
    lower_third_text: Optional[str] = Field(default=None, max_length=160)
    force: bool = False
    stack: Optional[StackIn] = None      # stacked two-clip layout; the output is 9:16, so preset must be "vertical"

    @model_validator(mode="after")
    def _shape(self):
        if self.stack:
            want = "landscape" if self.stack.layout == "side" else "vertical"
            if self.preset != want:
                raise ValueError("the %s layout needs preset '%s'" % (self.stack.layout, want))
        if self.pieces:
            return self
        if self.anchor_recording_id is None or self.in_frame is None or self.out_frame is None:
            raise ValueError("give either pieces, or anchor_recording_id with in_frame and out_frame")
        return self

    def piece_list(self):
        if self.pieces:
            return list(self.pieces)
        return [PieceIn(recording_id=self.anchor_recording_id, in_frame=self.in_frame, out_frame=self.out_frame)]


ALLOWED_ROLES = ("admin", "editor", "approver")


def _clean_roles(roles, role, required):
    if roles is None and role is not None:
        roles = [role]
    if roles is None:
        if required:
            raise ValueError("at least one role is required")
        return None
    out = sorted({r for r in roles}, key=ALLOWED_ROLES.index) if all(r in ALLOWED_ROLES for r in roles) else None
    if out is None:
        raise ValueError("roles must be from: admin, editor, approver")
    if not out:
        raise ValueError("at least one role is required")
    return out


class UserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=100)
    password: str
    role: Optional[str] = Field(default=None, pattern="^(admin|editor|approver)$")      # old single-role field, still accepted
    roles: Optional[List[str]] = None

    @model_validator(mode="after")
    def _roles(self):
        self.roles = _clean_roles(self.roles, self.role, required=True)
        return self


class UserPatchIn(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = Field(default=None, pattern="^(admin|editor|approver)$")      # old single-role field, still accepted
    roles: Optional[List[str]] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None

    @model_validator(mode="after")
    def _roles(self):
        self.roles = _clean_roles(self.roles, self.role, required=False)
        return self
