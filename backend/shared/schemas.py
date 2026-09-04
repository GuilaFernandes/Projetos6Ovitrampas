from pydantic import BaseModel, ConfigDict


class ORMSchema(BaseModel):
    """Base dos schemas que serializam models do SQLAlchemy."""

    model_config = ConfigDict(from_attributes=True)
