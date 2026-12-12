# cajal-technologies/talos

- **Upstream URL:** https://github.com/cajal-technologies/talos
- **Tier:** [`community-discovered`](../by-tier/community-discovered.md) | **Trust:** `community` (`github_search`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `33d92eb2ce0c90786dfc58ee9e590e3c74079024`
- **Formal Proof Files:** `386` (out of `634` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/cajal-technologies__talos.jsonl.gz` (4.5 KB)
- **Upstream Git Size:** `10.80 MB` | **Stars:** `202` | **License:** `AGPL-3.0`
- **Lean Toolchain:** `leanprover/lean4:v4.36.0` | **Last Pushed:** `2026-11-28T19:04:14Z`
- **Notes:** Auto-discovered via 6-hourly rolling GitHub Lean 4 ecosystem sweep.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo cajal-technologies/talos
python3 scripts/gigalean.py fetch cajal-technologies/talos --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 195 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 146 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 20 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 20 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 3 |
| [`algebra`](../by-domain/algebra.md) | 1 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `programs` | 195 |
| `computer-science-verification` | `interpreter` | 82 |
| `computer-science-verification` | `codelib` | 39 |
| `computer-science-verification` | `verifier` | 24 |
| `formalized-papers-general` | `codelib` | 20 |
| `logic-foundations` | `codelib` | 20 |
| `probability-statistics` | `interpreter` | 3 |
| `theoretical-physics-quantum-gravity` | `interpreter` | 1 |
| `computer-science-verification` | `scripts` | 1 |
| `algebra` | `verifier` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`verifier/template/module/Spec.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/verifier/template/module/Spec.lean)
- `computer-science-verification`: [`codelib/CodeLib.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib.lean)
- `computer-science-verification`: [`codelib/CodeLib/Attrs.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/Attrs.lean)
- `computer-science-verification`: [`codelib/CodeLib/Basic.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/Basic.lean)
- `formalized-papers-general`: [`codelib/CodeLib/Examples/Gcd.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/Examples/Gcd.lean)
- `formalized-papers-general`: [`codelib/CodeLib/Examples/MemCopyLoop.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/Examples/MemCopyLoop.lean)
- `formalized-papers-general`: [`codelib/CodeLib/Examples/MemFillLoop.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/Examples/MemFillLoop.lean)
- `logic-foundations`: [`codelib/CodeLib/SepLogic/CounterHostExample.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/SepLogic/CounterHostExample.lean)
- `logic-foundations`: [`codelib/CodeLib/SepLogic/CrossInstanceExample.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/SepLogic/CrossInstanceExample.lean)
- `logic-foundations`: [`codelib/CodeLib/SepLogic/HostCallExample.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/codelib/CodeLib/SepLogic/HostCallExample.lean)
- `probability-statistics`: [`interpreter/Interpreter/Wasm/Examples/Random.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/interpreter/Interpreter/Wasm/Examples/Random.lean)
- `probability-statistics`: [`interpreter/Interpreter/Wasm/Host/Random.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/interpreter/Interpreter/Wasm/Host/Random.lean)
- `probability-statistics`: [`interpreter/Interpreter/Wasm/Host/Random/Probability.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/interpreter/Interpreter/Wasm/Host/Random/Probability.lean)
- `tactics-meta-infrastructure`: [`programs/lean/HexDecodeStdio.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/programs/lean/HexDecodeStdio.lean)
- `tactics-meta-infrastructure`: [`programs/lean/HexDecodeStdio/Allocator.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/programs/lean/HexDecodeStdio/Allocator.lean)
- `tactics-meta-infrastructure`: [`programs/lean/HexDecodeStdio/AllocatorOperational.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/programs/lean/HexDecodeStdio/AllocatorOperational.lean)
- `theoretical-physics-quantum-gravity`: [`interpreter/Interpreter/Wasm/Examples/RefIsNull.lean`](https://github.com/cajal-technologies/talos/blob/33d92eb2ce0c90786dfc58ee9e590e3c74079024/interpreter/Interpreter/Wasm/Examples/RefIsNull.lean)
