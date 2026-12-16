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
    obey_robots_txt: Literal[True]
    autothrottle: bool
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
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
    seed: int | None
    top_p: float | None = Field(gt=0, le=1)
    top_k: int | None = Field(ge=1)
    max_output_tokens: int | None = Field(ge=1)
    thinking_level: Literal["MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH"] | None
    batch_size: int = Field(ge=1, le=50)
    requests_per_minute: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    backoff_base_seconds: float = Field(gt=0)
    backoff_max_seconds: float = Field(gt=0)
    retry_rounds: int = Field(ge=0)
    request_timeout_seconds: float = Field(gt=0)
    description_chars: int = Field(ge=100)
    vague_categories: list[str] = Field(min_length=1)


class EvalConfig(StrictModel):
    gold_size: int = Field(ge=1)
    seed: int
    min_accuracy: float = Field(ge=0, le=1)
    top_confusions: int = Field(ge=1)
    review_sample: dict[Literal["High", "Medium", "Low"], int]


class DemoConfig(StrictModel):
    seed: int
    new: int = Field(ge=0)
    removed: int = Field(ge=0)
    price_changes: int = Field(ge=0)


class MonitorConfig(StrictModel):
    demo: DemoConfig


class PathsConfig(StrictModel):
    data_dir: Path
    staging_dir: Path
    log_dir: Path

    # Resolve every configured folder against the repository root.
    @field_validator("*")
    @classmethod
    def from_repo_root(cls, value: Path) -> Path:
        return ROOT / value

    # Latest crawl as scraped, one book per line (overwritten each crawl).
    @property
    def raw_books(self) -> Path:
        return self.staging_dir / "books.jsonl"

    # Latest crawl's "N results" counts per category and site-wide.
    @property
    def raw_expected(self) -> Path:
        return self.staging_dir / "expected.json"

    # Current validated dataset with AI columns.
    @property
    def clean_csv(self) -> Path:
        return self.staging_dir / "catalogue.csv"

    # Rejected rows and completeness checks from the last validation.
    @property
    def validation_report(self) -> Path:
        return self.staging_dir / "validation_report.json"

    # AI labels cached by UPC.
    @property
    def ai_cache(self) -> Path:
        return self.staging_dir / "ai" / "ai_cache.json"

    # Every Gemini request and response.
    @property
    def prompt_log(self) -> Path:
        return self.log_dir / "prompt_log.jsonl"

    # Gold-set accuracy results.
    @property
    def eval_results(self) -> Path:
        return self.staging_dir / "ai" / "eval_results.json"

    # Manual review sheet of AI labels.
    @property
    def manual_review(self) -> Path:
        return self.staging_dir / "ai" / "manual_review.csv"

    # Score of the manual review sheet.
    @property
    def review_results(self) -> Path:
        return self.staging_dir / "ai" / "review_results.json"

    # Weekly full-dataset snapshots.
    @property
    def snapshots_dir(self) -> Path:
        return self.data_dir / "snapshots"

    # Weekly change reports.
    @property
    def changes_dir(self) -> Path:
        return self.data_dir / "changes"

    # Change report of the seeded demo.
    @property
    def demo_changes(self) -> Path:
        return self.staging_dir / "demo_changes.csv"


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
