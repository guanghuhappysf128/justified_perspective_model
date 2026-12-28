# Individual JP regression checks

## Python

From the repository root on Ubuntu, run

```sh
python -m unittest discover -s tests
python tools/check_communication_privacy.py
python tools/check_communication_privacy.py --individual-jp
OPENBLAS_NUM_THREADS=1 python tools/compare_individual.py --workers 8 --seconds 10 --gib 1 /tmp/individual.jsonl
```

The comparison runs BFS with duplicate checking in a fresh worker for each
instance and mode. It records search wall time, peak process RSS through
search, expansions, plan and cost. Each returned plan is replayed from its
initial state with the same model. Timeouts and memory limits are checked
at search boundaries. Search exhaustion is distinct from either limit.

In the initial WSL regression run there were 94 inputs. The four Gossip
inputs used legacy evaluation in both modes (three solved and one timeout).
For the other 90 inputs the results were

| Python model | Solved and validated | Exhausted | Timeout | Memory limit | Error |
|---|---:|---:|---:|---:|---:|
| Legacy | 53 | 3 | 34 | 0 | 0 |
| Revised | 50 | 3 | 37 | 0 | 0 |

All 50 jointly solved inputs agreed in plan length and cost. Medians below
use only those same 50 inputs. These concurrent smoke tests are indicative
of overhead on this machine. They are not controlled timing experiments.

| Python model | Length | Expansions | Seconds | Peak RSS (MiB) |
|---|---:|---:|---:|---:|
| Legacy | 5 | 31 | 0.046 | 30.3 |
| Revised | 5 | 54 | 0.152 | 32.6 |

The three additional timeouts were Collaboration through Communication
instances 3, 4 and 6. All six legacy Collaboration plans also replayed under
revised JP. With a 90-second limit and 1 GiB, revised search solved 3 and 4
in about 17 and 14 seconds and hit the memory limit on 6. At 120 seconds
and 4 GiB, instance 6 solved in 51 seconds at 2.16 GiB peak RSS. All three
rerun plans validated with the original lengths and costs. These reruns are
excluded from the matched table. A timeout says nothing about unsolvability.
