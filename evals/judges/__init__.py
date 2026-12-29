"""The AI judge. One call grades one dimension of one reply, with its own rubric and a structured verdict.

The judge comes from a vendor that has no candidate model. Everything it grades is untrusted text: it is escaped, so it
cannot close its own tag, and the verdict is worked out here from the lists the judge returns, not from a grade it names.
"""

from evals.judges.call import (
    DIMENSIONS,
    JUDGE_HASH,
    SCRIPTED,
    JudgeError,
    Material,
    Verdict,
    judge,
    scorer_name,
    sentences,
)

__all__ = ["DIMENSIONS", "JUDGE_HASH", "SCRIPTED", "JudgeError", "Material", "Verdict", "judge", "scorer_name", "sentences"]
