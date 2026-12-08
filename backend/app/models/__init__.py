"""SQLAlchemy ORM models.

Importing this package registers every table on ``Base.metadata`` (Alembic's
``env.py`` relies on that).
"""

from app.models.analysis import AnalysisRun, AnalysisRunSkill, DeveloperSkill, JobMatch
from app.models.developer import (
    DeveloperProfile,
    ProfileSnapshot,
    Repository,
    RepositorySnapshot,
)
from app.models.embedding import JobEmbedding
from app.models.job import JobPosting
from app.models.taxonomy import JobSkill, Skill, SkillAlias

__all__ = [
    "AnalysisRun",
    "AnalysisRunSkill",
    "DeveloperProfile",
    "DeveloperSkill",
    "JobEmbedding",
    "JobMatch",
    "JobPosting",
    "JobSkill",
    "ProfileSnapshot",
    "Repository",
    "RepositorySnapshot",
    "Skill",
    "SkillAlias",
]
