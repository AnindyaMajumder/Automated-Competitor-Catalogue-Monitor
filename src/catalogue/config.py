import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILE = ROOT / "config.yml"
ENV_FILE = ROOT / ".env"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CrawlConfig(StrictModel):
    concurrent_requests: int = Field(ge=1, le=16)
    download_delay: float = Field(ge=0)
    autothrottle_start_delay: float = Field(gt=0)
    autothrottle_target_concurrency: float = Field(gt=0)
    retry_times: int = Field(ge=0)
    user_agent: str = Field(min_length=1)


class AIConfig(StrictModel):
    model: str = Field(min_length=1)
    fallback_model: str | None = None
    temperature: float = Field(ge=0, le=2)
    batch_size: int = Field(ge=1, le=50)
    requests_per_minute: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    request_timeout_seconds: float = Field(gt=0)
    description_chars: int = Field(ge=100)
    vague_categories: list[str] = Field(min_length=1)


class EvalConfig(StrictModel):
    gold_size: int = Field(ge=1)
    seed: int
    min_accuracy: float = Field(ge=0, le=1)
    review_sample: dict[Literal["High", "Medium", "Low"], int]


class DemoConfig(StrictModel):
    seed: int
    new: int = Field(ge=0)
    removed: int = Field(ge=0)
    price_changes: int = Field(ge=0)


class MonitorConfig(StrictModel):
    demo: DemoConfig


class PathsConfig(StrictModel):
    raw_dir: Path
    clean_csv: Path
    validation_report: Path
    log_dir: Path
    ai_cache: Path
    prompt_log: Path
    eval_results: Path
    manual_review: Path
    review_results: Path
    snapshots_dir: Path
    changes_dir: Path
    demo_dir: Path

    # Resolve every configured path against the repository root.
    @field_validator("*")
    @classmethod
    def from_repo_root(cls, value: Path) -> Path:
        return ROOT / value


class Config(StrictModel):
    crawl: CrawlConfig
    ai: AIConfig
    eval: EvalConfig
    monitor: MonitorConfig
    paths: PathsConfig


# Read config.yml into a validated Config, failing fast on unknown or invalid keys.
def load_config(path: Path = CONFIG_FILE) -> Config:
    return Config(**yaml.safe_load(path.read_text()))


# Load KEY=VALUE lines from the local .env file without overriding real environment variables.
def load_env_file(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))
