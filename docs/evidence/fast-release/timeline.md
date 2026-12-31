# Release timeline · 2026-12-31 UTC

Times are minutes and seconds. Workflow intervals include queues and retries.
Pages links identify the stable documentation commit. Independent installation
and final smoke completion were not timestamped consistently.

| Version | Main CI | Publish workflow | Archive workflow | Archive attempts | Pages ready (UTC) | Publish start to last workflow or Pages | Main CI start to same point |
|---|---:|---:|---:|---:|---|---:|---:|
| v0.19.0 | [4:52](https://github.com/commit3296/adler/actions/runs/52300365902) | [5:21](https://github.com/commit3296/adler/actions/runs/52300365939) | [35:26](https://github.com/commit3296/adler/actions/runs/52301258259) | 2 | [2026-12-28T13:10:42Z](https://github.com/commit3296/adler-docs/commit/a307b7ec0fedb33292b8265eb38bc469843ab1ef) | 40:46 | 40:46 |
| v0.20.0 | [6:38](https://github.com/commit3296/adler/actions/runs/52322662364) | [6:30](https://github.com/commit3296/adler/actions/runs/52322662607) | [46:54](https://github.com/commit3296/adler/actions/runs/52323878359) | 2 | [2026-12-28T16:04:20Z](https://github.com/commit3296/adler-docs/commit/faa9aa6ce9ad9436e6194a37974382e0df94ddfa) | 54:50 | 54:50 |
| v0.21.0 | [5:46](https://github.com/commit3296/adler/actions/runs/52380559284) | [5:45](https://github.com/commit3296/adler/actions/runs/52380559141) | [222:10](https://github.com/commit3296/adler/actions/runs/52381508927) | 14 | [2026-12-28T20:44:27Z](https://github.com/commit3296/adler-docs/commit/70addd5dc34ee50614eb8ee88065b1683a6ee0ef) | 227:53 | 227:53 |
| v0.22.0 | [6:05](https://github.com/commit3296/adler/actions/runs/52528729966) | [5:09](https://github.com/commit3296/adler/actions/runs/52535659546) | [17:42](https://github.com/commit3296/adler/actions/runs/52536569300) | 1 | [2026-12-29T14:05:13Z](https://github.com/commit3296/adler-docs/commit/8ea3875295284e311558abc9c0aa979c58a855a7) | 22:48 | 62:48 |
| v0.23.0 | [7:53](https://github.com/commit3296/adler/actions/runs/52607557168) | [5:24](https://github.com/commit3296/adler/actions/runs/52620089738) | [20:42](https://github.com/commit3296/adler/actions/runs/52620984265) | 1 | [2026-12-29T22:11:13Z](https://github.com/commit3296/adler-docs/commit/6a6cc97784493449b88691ebd1eabc7c5d46b756) | 28:11 | 100:49 |

Median observed main interval across 5 versions is **62:48**.

Of 23 manual archive runs, 14 succeeded, 2 failed and 7 were cancelled.
Successful runs ranged from 16:33 to 201:33 with a median of 27:34.5.
These dispatches include different revisions, retries and test scenarios.

| RC telemetry | Sampled interval (s) | Misses out of 60 |
|---|---:|---:|
| rc1-local-a710163 | 153.253 | 5 |
| rc1-native-a710163 | 151.252 | 8 |
| rc1-local-c8f2808 | 151.253 | 4 |
| rc1-native-c8f2808 | 154.640 | 10 |

v0.21.0 cancelled jobs with no assigned runner or executed steps

- aarch64-apple-darwin × 13
- x86_64-apple-darwin × 2
