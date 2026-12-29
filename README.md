# Internal knowledge assistant, with proof that it works

Employees ask HR, IT and policy questions and get a cited answer.
The project's focus is the harder half of the job: showing a client, with evidence, that the answers can be trusted.

Every version is scored on accuracy, relevance, groundedness, completeness, safety and compliance, latency, cost and business impact.

## Status

The proof of concept is built and has been evaluated on the 199 development queries.
**All judged scores are provisional until people have checked the AI judge, and no version has passed every target.**
See [the experiments](docs/experiments.md) for every version tried, with its margins.

| Part | State |
| --- | --- |
| 27 policy documents, including deliberate traps | Done |
| 300 test queries with quoted evidence | Done |
| Assistant, evaluation engine, web app, Claude Code server | Built |
| Three versions scored on the development queries | Done, provisional |
| Check of the AI judge by people | Waiting |
| Final score on the 101 held-back queries | Not run |
| Enterprise systems: SharePoint, Entra, Slack | Planned in [AGENTS.md](AGENTS.md) |

## One result so far

Plain keyword search finds all the evidence a question needs, within its top five sections, for **74% of answerable dev queries and 54% of the hard ones**.
That is the bar better retrieval has to beat.

## Look around

- Open `docs/wireframe/index.html` in a browser. It needs no server.
- Read the [evaluation plan](docs/evaluation-plan.md) for the targets, methods and known limits.
- Read [From proof of concept to 10,000 employees](docs/enterprise-guide.md) for the enterprise design, tools, tests and rollout.
- Read the [data model](docs/data-model.md) for how a live answer is traced to the exact version that produced it.

## Check it yourself

Python 3.12 or later, with no packages to install and no API key:

```bash
python scripts/build_dataset.py
python scripts/audit_dataset.py
```

The first command rebuilds the dataset and fails if any evidence quote is not in its source document.

## Use any model

Models are reached through OpenRouter, so a client can switch vendor by editing [config/models.toml](config/models.toml).
Copy `.env.example` to `.env`, add your keys, and check them without sending a prompt:

```bash
pip install -r requirements.txt
python scripts/check_keys.py
```

## About the data

Fernhollow Logistics is a fictional company, and all of its policies are invented.
They are not legal or HR advice.
The 300 queries are synthetic: they imitate how employees write and were not collected from real people.
In a client project, this set would be replaced by a sample of real tickets with personal data removed.

## License

[Apache License 2.0](LICENSE).
You may use, change and sell work based on this project, including the documents and test queries.
Keep the license and the [NOTICE](NOTICE) file with any copy you share, and mark the files you changed.
