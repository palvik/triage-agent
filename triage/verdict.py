"""FailureVerdict: the structured answer of the LLM for one failure group."""
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["PRODUCT", "TEST", "SYSTEM", "UNKNOWN"]
Severity = Literal["Highest", "High", "Medium", "Low", "Lowest"]

EvidenceKind = Literal["test", "frame", "hunk", "message"]


class Evidence(BaseModel):
    kind: EvidenceKind = Field(
        description="test = a failed test; frame = a stack frame; hunk = a diff hunk; "
        "message = a quote from a failure message."
    )
    ref: str = Field(
        description="Exact reference copied from the input: test id (Class#method()) for test, "
        "File.java:line for frame, hunk id for hunk, a short exact quote for message."
    )
    why: str = Field(description="Why this supports the verdict, one sentence.")


class FailureVerdict(BaseModel):
    category: Category = Field(
        description="PRODUCT = bug in WireMock main code; TEST = the test itself is wrong or outdated; "
        "SYSTEM = environment problem (port, memory, time zone, network, file permissions); "
        "UNKNOWN = the evidence is not enough to decide.")
    confidence: float = Field(ge=0, le=1, description="How sure you are in the category, from 0 to 1.")
    severity: Severity = Field(description="Impact of the problem, on the Jira Priority scale.")
    show_stopper: bool = Field(description="True only if the problem blocks a release.")
    summary: str = Field(description="One-line bug title, under 100 characters.")
    root_cause: str = Field(description="What is wrong and why the tests fail, in 2-5 sentences.")
    suspected_hunk: str | None = Field(
        description="Id of the diff hunk that caused the failure, copied exactly from the input; "
                    "null if no hunk is responsible.")
    evidence: list[Evidence] = Field(
        description="Facts from the input that support the verdict; at least one.")

