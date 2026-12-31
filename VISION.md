# Adler product vision

**Adler is a standalone username search tool that developers can easily
integrate into existing workflows.** People can review their own public
profiles directly. Programs can consume the same evidence and uncertainty.

This is a proposed long-term direction. The [roadmap](PLAN.md) sets release
priorities and the [changelog](CHANGELOG.md) records shipped behavior.

## What simple integration means

- Run one command in a terminal. Use versioned JSON in scripts.
- Use HTTP from an application, embed the Rust library directly or connect
  an AI client through MCP. The caller chooses the model and the interface.
- Keep the core usable without an AI service, account or API key.
- Document defaults, errors and partial results. With the same scope and
  evidence, every interface should give the same verdict. Explain scope
  differences explicitly, including the base catalog used by MCP.
- Ship a minimal, tested offline example for each interface. Document
  breaking changes and provide a migration example before release.

The integration test is simple. Can a new developer get a structured
result, handle an incomplete run and upgrade without parsing display text?

## What a successful review looks like

1. **Choose the scope.** Enter a username, see which sites are eligible
   and decide whether to keep local history. Explain what will leave the
   device before sending requests.
2. **Understand the result.** Show the profile link, observation time and
   a short reason for each verdict. A matching username alone cannot
   establish ownership. Keep a user's ownership notes separate from what
   Adler observed.
3. **Know what remains open.** Distinguish a supported negative from a
   blocked request, an ambiguous response and a check that never ran.
   Account for every selected site exactly once.
4. **Return later.** Show meaningful changes since the previous review.
   Flag incompatible rules, outages and incomplete runs so they cannot
   imply that an account disappeared.
5. **Control the record.** Let the user inspect, retain, delete or export
   results deliberately. Preview what a shared report will disclose.
   Keep the same meaning in the Web UI, CLI, library, API and MCP.

## A report someone can act on

Illustrative numbers for 100 selected sites, counted once each.

| Result | Sites | What the user learns |
| --- | ---: | --- |
| Matching profile observed | 8 | Review these links and decide which profiles are yours. |
| No matching profile found | 72 | The site gave a clear negative at the time of the check. |
| Inconclusive | 12 | Inspect the reason before drawing a conclusion. |
| No result received | 8 | The review is incomplete. These sites remain unchecked. |

Here 80 of 100 selected sites have a definite answer. Measuring accuracy requires
an independent reference. Sites excluded before selection appear separately.

## How we judge progress

Measure both the effort to integrate Adler and the quality of its answers.

| Question | Evidence to publish |
| --- | --- |
| Can a developer integrate Adler? | Time from installed prerequisites to the first parsed result, successful offline examples, handling of invalid requests and incomplete results, and compatibility with the previous release. |
| Are answers correct? | Precision, recall and false positive rate on an independently labelled, consented panel, with uncertainty intervals, dates and sample limits. |
| How much was resolved? | Distinct sites with a definite answer divided by selected sites. Show exclusions, inconclusive results, failures and cancellations alongside it. |
| Can people interpret the report? | In usability tests, ask participants to distinguish ownership from a match, identify unchecked sites and explain one change without assistance. Record success and time. |
| Is the catalog maintained? | Share of entries with current, dated validation, plus unresolved metadata gaps and expired evidence. Separate catalog size from measured availability. |
| Is it dependable? | Cross-client agreement, protected history preserved, redaction checks, median and p95 latency on comparable workloads. |

Keep unknown values visible. Report the population and denominator for
each measure. A voluntary panel only supports statements about that panel.
Synthetic tests establish regression behavior. Set numerical targets for
user outcomes after a credible baseline exists.

## How to choose between features

Protect user data and correct misleading conclusions first. Then improve
the number of reliably answered questions and reduce manual review work.
Expand the catalog when entries can be maintained and verified. For every
proposal, name the user decision it improves, how to measure that change
and what could get worse. A larger catalog or a faster run alone cannot
justify more unsupported conclusions.
