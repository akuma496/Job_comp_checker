from ingestion.ashby import AshbyIngestor
from ingestion.base import AtsIngestor
from ingestion.greenhouse import GreenhouseIngestor
from ingestion.lever import LeverIngestor
from ingestion.smartrecruiters import SmartRecruitersIngestor
from ingestion.workable import WorkableIngestor

ATS_REGISTRY: dict[str, type[AtsIngestor]] = {
    "greenhouse": GreenhouseIngestor,
    "lever": LeverIngestor,
    "ashby": AshbyIngestor,
    "workable": WorkableIngestor,
    "smartrecruiters": SmartRecruitersIngestor,
}
