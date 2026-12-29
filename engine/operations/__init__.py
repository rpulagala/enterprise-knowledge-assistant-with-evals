"""What the console and the operations screens need: documents, monitoring, alerts, content gaps, runs and live reviews.

Import the modules by name, for example `from engine.operations import documents`. Everything here uses full database rights, so
the caller checks the role first with access.require(). Scoring, gates, comparisons and reviews of evaluation answers are
not repeated here. They come from evals.runner.
"""
