from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Matches the NUMERIC(18, 4) database columns.
DecimalValue = Annotated[Decimal, Field(max_digits=18, decimal_places=4)]


class StrictModel(BaseModel):
    """Rejects unknown keys, trims text and treats blank text as missing."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def blank_strings_are_missing(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {
                key: None if isinstance(value, str) and not value.strip() else value
                for key, value in data.items()
            }
        return data
