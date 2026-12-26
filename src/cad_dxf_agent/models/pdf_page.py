"""Displayed PDF coordinates and reviewer-confirmed sheet labels."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    PositiveInt,
    StringConstraints,
    model_validator,
)

PositiveLength = Annotated[FiniteFloat, Field(gt=0)]
Point = tuple[FiniteFloat, FiniteFloat]
Segment = tuple[Point, Point]
Rectangle = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]


class PageFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    page: PositiveInt
    coordinate_frame: Literal["displayed PDF crop, top-left origin"] = (
        "displayed PDF crop, top-left origin"
    )
    width: PositiveLength
    height: PositiveLength


class LabelRegion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    frame: PageFrame
    region: Rectangle
    field: Literal["sheet_number", "sheet_title"]

    @model_validator(mode="after")
    def validate_region(self):
        left, top, right, bottom = self.region
        if not (0 <= left < right <= self.frame.width and 0 <= top < bottom <= self.frame.height):
            raise ValueError(
                "label region must lie inside the displayed page and have positive area"
            )
        return self


class SuggestedLabel(LabelRegion):
    status: Literal["suggested"]
    text: str


class ReviewedLabel(LabelRegion):
    schema_version: Literal[1]
    status: Literal["reviewed"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
