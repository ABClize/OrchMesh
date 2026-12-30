"""The public decisions a task owner can make and the cards that request them."""

import json
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from pydantic_ai_harness.ask_user import QuestionOption


@dataclass(frozen=True)
class ApprovalDecision:
    """Only a resolved approval row can authorize replay of this exact call."""

    pause_id: str
    operation_id: str
    approved: bool
    reason: str
    # Workflow errors can be shared. Keep owner notes in the private reply.
    public_denial: str = "审批被拒绝或已过期，未执行。"

    @property
    def denial_message(self) -> str:
        message = self.public_denial
        if self.reason:
            message += "以下是拒绝备注，仅供参考。" + json.dumps(
                self.reason, ensure_ascii=False
            )
        return message


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Choice(StrictInput):
    id: str
    selected: list[str] = Field(default_factory=list, max_length=32)
    custom: str | None = Field(default=None, max_length=16000)


class Answers(StrictInput):
    kind: Literal["question"]
    answers: list[Choice] = Field(min_length=1, max_length=32)
    share_answer: StrictBool = False


class Approval(StrictInput):
    kind: Literal["approval"]
    approved: StrictBool
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def check_reason(self):
        if self.approved and self.reason is not None:
            raise ValueError("Only a denial may include a reason")
        return self


class Acknowledgement(StrictInput):
    kind: Literal["review"]
    acknowledge: StrictBool

    @model_validator(mode="after")
    def acknowledged(self):
        if not self.acknowledge:
            raise ValueError("Expected explicit acknowledgement")
        return self


class ActionAnswer(StrictInput):
    pause_id: str = Field(min_length=1, max_length=64)
    call_id: str = Field(min_length=1, max_length=256)
    answer: Annotated[Answers | Approval | Acknowledgement, Field(discriminator="kind")]


class Card(BaseModel):
    pause_id: str
    call_id: str


class QuestionItem(BaseModel):
    id: str
    question: str
    multi_select: bool
    options: list[QuestionOption]


class QuestionCard(Card):
    kind: Literal["question"]
    questions: list[QuestionItem]
    deadline: float
    shared: bool = False


class ApprovalCard(Card):
    kind: Literal["approval"]
    deadline: float
    tool: str
    connection: str
    host: str
    arguments: str


class WorkflowReviewCard(Card):
    kind: Literal["workflow_review"]
    deadline: float
    title: str
    instruction: str
    report: str
    context: dict[str, str | int | bool] = Field(default_factory=dict)


class ReviewCard(Card):
    kind: Literal["review"]
    tool: str
    operation_id: str


HumanAction = Annotated[
    QuestionCard | ApprovalCard | ReviewCard | WorkflowReviewCard,
    Field(discriminator="kind"),
]


class TaskActions(BaseModel):
    task_id: str
    parent_id: str | None
    name: str
    actions: list[HumanAction]


class OperationNotice(BaseModel):
    task_id: str
    name: str
    operation_id: str
    tool: str
    registered_at: float
    acknowledged: bool
    receipt_recorded: bool = False
