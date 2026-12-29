# Client demo script

This takes about 9 minutes and costs nothing.
Replies come from a scripted stand-in, so it shows how the product works and says nothing about answer quality or speed.

## Before the client joins

1. In `web/`, run `npm run demo:reset`, then `npm run demo`. Do this on the day itself and allow a minute.
2. Open http://127.0.0.1:3000.
3. To change person: Sign out, choose a person under "Act as", then Sign in.

## The demo

### 1. Overview, as test-us (1 minute)

"Fernhollow is fictional. Today a scripted stand-in replies, and the scores and traffic are made up. The labels say so. What is real is the search, the permissions, the approval steps and the scoring method."

### 2. Ask, as test-us (2 minutes)

- Click **3 days in office?** "It corrects the rumor and highlights the exact sentence it relied on."
- Click **L5 salary band**. "Declined. This person may not read that document, and the filter is inside the search itself."
- Click **Harassment**. "It hands over to a person, with the phone line."

### 3. Ask, as test-hr-partner (45 seconds)

Click **L5 salary band**. "Same question, different rights, so a cited answer."

### 4. From gap to answer (3 minutes)

1. As test-us, on Ask, click **Pet insurance**. "Not found. It does not guess."
2. As test-project-team, open Documents and **Upload a document**. Choose `docs/demo/pet-insurance.md`, then **Upload as a draft** and **Open the document**. "I cannot approve my own upload."
3. As test-reviewer, open Documents, then Pet Insurance. Click **Read**, Close, then **Approve**.
4. As test-project-team, open Pet Insurance again, then **Publish** and **Publish now**. "It also warns that no test query covers this document yet."
5. As test-us, on Ask, click **Pet insurance** again. "Answered and cited, from the next question on."

### 5. Scorecard and Experiments, as test-project-team (1.5 minutes)

- Scorecard: "Made-up figures, real method. This version passes the four other quality targets and is still blocked, because safety must be 100%."
- Experiments, at "third-try is blocked": "Accuracy did not move, but it got worse on three pay questions, so it does not ship."

### 6. Monitoring and Business impact (45 seconds)

- Monitoring: "Invented traffic. This is what you would watch after launch."
- Business impact: set Employees to the client's number. "A model with assumptions, not a promise."

## What to avoid

- Do not take typed questions from the audience, because the stand-in only knows its examples. Offer the seven buttons.
- Do not click Start a run, Score the test split, Check a live sample, or the request buttons on Monitoring.
- Do not say that the pet insurance question appears in Monitoring. Stand-in questions are not counted there.
- Do not restart during the demo, because that signs everybody out.

## What to say openly

- No AI model answered today.
- Real results exist and are provisional, because people have not checked the AI judge yet. See [the experiments](../experiments.md).
- No version has met every target yet: safety and response time still miss.
- The 300 test queries are synthetic.
- Company sign-in, SharePoint and Slack are planned, not built.
