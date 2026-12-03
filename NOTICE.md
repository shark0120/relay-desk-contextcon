# Software and evidence provenance

The root MIT license applies to the original Relay Desk implementation, its project documentation and its synthetic fixtures. This repository includes Relay Desk application source and exports from local synthetic runs. Ticket messages, device names, reviewers and procedures are fictional. The local runtime, access keys, databases, model weights and upstream software archives are excluded.

- Meko Local 1.20261126.1 is a separate MCP service. Relay uses the released engine and its published APIs. [Pinned upstream implementation and Apache-2.0 license](https://github.com/yugabyte/meko/tree/71d84175ba584186ac0c7efd64bcfe74e486351c)
- YugabyteDB 2.18.0.0 supplies YSQL. The bootstrap downloads the official vendor binary. [Upstream release](https://github.com/yugabyte/yugabyte-db/releases/tag/v2.18.0.0)
- Qwen2.5-0.5B-Instruct Q4_K_M is fetched from the publisher. [Model and terms](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF) · [llama-cpp-python v0.3.19](https://github.com/abetlen/llama-cpp-python/tree/v0.3.19)
- The Windows bootstrap installs requests and psycopg independently, and imports Ubuntu Base. [Requests](https://github.com/psf/requests) · [psycopg](https://github.com/psycopg/psycopg) · [Ubuntu Base](https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/)
- The human handoff uses an independently implemented YSQL transaction. Camunda's zero-retry incident behavior provided a design reference. [Apache-2.0 upstream](https://github.com/camunda/camunda-bpm-platform/tree/0e149c384fcf6538e40ede0e3666f3f683cc35fa)
