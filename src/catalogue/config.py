from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILE = ROOT / "config.yml"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CrawlConfig(StrictModel):
    concurrent_requests: int = Field(ge=1, le=16)
    download_delay: float = Field(ge=0)
    autothrottle_start_delay: float = Field(gt=0)
    autothrottle_target_concurrency: float = Field(gt=0)
    retry_times: int = Field(ge=0)
    user_agent: str = Field(min_length=1)


class PathsConfig(StrictModel):
    raw_dir: Path
    clean_csv: Path
    validation_report: Path
    log_dir: Path

    # Resolve every configured path against the repository root.
    @field_validator("*")
    @classmethod
    def from_repo_root(cls, value: Path) -> Path:
        return ROOT / value


class Config(StrictModel):
    crawl: CrawlConfig
    paths: PathsConfig


# Read config.yml into a validated Config, failing fast on unknown or invalid keys.
def load_config(path: Path = CONFIG_FILE) -> Config:
    return Config(**yaml.safe_load(path.read_text()))
