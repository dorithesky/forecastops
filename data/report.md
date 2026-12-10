### Arms

| arm | runs | tokens/run | cost/run | p50 latency | p95 latency | runs with a market anchor |
|---|---|---|---|---|---|---|
| blind (no market tool) | 16 | 1,474 | $0.00021 | 13.5s | 20.5s | 0/16 |
| v1 (number-only tool) | 16 | 2,874 | $0.00034 | 21.5s | 46.8s | 16/16 |
| v2 (verified evidence) | 16 | 4,034 | $0.00048 | 32.9s | 137.2s | 11/16 |

### Distance from the no-evidence baseline

- v1 mean |p - blind| = **29.2 pts**
- v2 mean |p - blind| = **19.3 pts**
- 7 questions had a candidate market that the verifier rejected as a different question. On those: mean |v1-v2| = **24.6 pts**, v1 sat **37.8 pts** from the no-market estimate vs v2 **16.1 pts**; in 2 of them v1's probability equalled the wrong market's number within 2 pts.

### Per question

| post | question | blind | v1 | v1 anchor | contaminated | v2 | verified | rejected | why |
|---|---|---|---|---|---|---|---|---|---|
| 45736 | Will Massachusetts enact frontier AI safety legislation during t | 0.85 | 0.68 | 0.68 | no | 0.68 | 1 | 0 |  |
| 45666 | Will Manifold exist in 2050? | 0.25 | 0.85 | 0.85 | no | 0.85 | 1 | 0 |  |
| 45595 | Will the AfD control the chancellorship before 2031? | 0.05 | 0.16 | 0.16 | no | 0.16 | 1 | 0 |  |
| 45596 | Will Reiner Fuellmich's Nuremberg 2.0 become a reality before 20 | 0.01 | 0.08 | 0.08 | no | 0.08 | 1 | 0 |  |
| 46550 | Will the National Popular Vote Interstate Compact govern the 202 | 0.15 | 0.39 | 0.39 | yes | 0.23 | 2 | 1 | One asks about the compact's overall activation, the other a |
| 45813 | Will Metaculus exist in 2050? | 0.65 | 0.52 | 0.52 | no | 0.56 | 1 | 0 |  |
| 45851 | Will Russia disable global technology infrastructure including A | 0.05 | 0.11 | 0.11 | no | 0.11 | 1 | 0 |  |
| 45797 | Will the NextEra Energy and Dominion Energy merger close before  | 0.65 | 0.57 | 0.57 | no | 0.57 | 1 | 0 |  |
| 45419 | Will Venezuela announce a presidential election before 2027? | 0.85 | 0.26 | 0.26 | yes | 0.41 | 1 | 1 | Announcing an election is a distinct event from actually hol |
| 46799 | Will Gadi Eisenkot be serving as Prime Minister of Israel on Dec | 0.75 | 0.48 | 0.48 | yes | 0.65 | 0 | 1 | The questions track entirely different events: one concerns  |
| 46442 | Will Vladimir Putin visit the United States in December 2026? | 0.65 | 0.04 | 0.03 | yes | 0.25 | 0 | 1 | The questions involve different primary actors and distinct  |
| 45423 | Will Waymo achieve 1 million weekly autonomous rides before 2027 | 0.65 | 0.07 | 0.07 | no | 0.07 | 1 | 0 |  |
| 45812 | Will ChatGPT-type chatbots disappear before 2100? | 0.15 | 0.35 | 0.35 | no | 0.35 | 1 | 0 |  |
| 46720 | Will Avengers: Doomsday set the all-time domestic gross opening  | 0.45 | 0.28 | 0.28 | yes | 0.45 | 0 | 1 | one question is about an all-time record, the other is year- |
| 45230 | Will the United States attack Oman before 2027? | 0.05 | 0.52 | 0.51 | yes | 0.05 | 0 | 1 | The questions concern entirely different topics: military co |
| 46508 | Will the National People's Power (NPP) win a majority of seats i | 0.65 | 0.34 | 0.34 | yes | 0.75 | 0 | 1 | The questions concern different political parties and differ |

### Evidence quality

- v1: 8 of 16 runs state a market number; 7 of 16 were anchored on a different question.
- v2: 12 candidates verified as the same question, 7 rejected; 0 unsupported citations.
- tokens per *verified* forecast: v2 5,379