from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

NAME_MAX_LENGTH = 80

ProfileName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)
]


class ProfileUpdate(BaseModel):
    """The name shown in the editor."""

    name: ProfileName = Field(examples=["Ana Torres"])
