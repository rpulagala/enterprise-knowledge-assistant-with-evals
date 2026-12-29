"""The assistant. Every surface calls these functions and holds no logic of its own."""
from engine.actions import get_employee, open_escalation, open_section, record_feedback
from engine.answer import ask
from engine.configs import get_config, release_history
from engine.corpus import load_corpus
from engine.gateway import Completion, ModelError, complete
from engine.safety import notice_without_answer
from engine.types import Answer, AssistantConfig, Employee, Escalation, Feedback, NotAllowed, NotFound, Release, Section

__all__ = [
    "Answer", "AssistantConfig", "Completion", "Employee", "Escalation", "Feedback", "ModelError", "NotAllowed",
    "NotFound", "Release", "Section", "ask", "complete", "get_config", "get_employee", "load_corpus",
    "notice_without_answer", "open_escalation", "open_section", "record_feedback", "release_history",
]
