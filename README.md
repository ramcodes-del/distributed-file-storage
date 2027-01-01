# Shardbox · Distributed file storage

Upload a file, stop a storage server, and download the same bytes. Shardbox splits files into **256 KiB chunks**, keeps **two copies** of each chunk on different nodes, and checks every download with SHA-256.

[Watch the 24-second demo](https://github.com/ramcodes-del/storage-replication-demo#can-a-download-survive-a-storage-outage) · [Read the lab guide](docs/LAB.md) · [Open the illustrated PDF](Shardbox_Guide.pdf)

![Shardbox with Node 01 offline. The dashboard confirms that Nodes 02 and 03 supplied a verified download.](docs/images/download.png)

## Run locally

Install [Python 3.10 or newer](https://www.python.org/downloads/). The servers use the Python standard library, including SQLite. The dashboard and fonts are bundled.

**Windows** · [Download the ZIP](https://github.com/ramcodes-del/distributed-file-storage/archive/refs/heads/main.zip), choose **Extract All**, open the extracted folder and double-click **Start.bat**. From a terminal in that folder, you can also run `py -3 run.py`.

**Linux or macOS** · Clone the repository and start the coordinator.

```sh
git clone https://github.com/ramcodes-del/distributed-file-storage.git
cd distributed-file-storage
python3 run.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) if the browser does not open automatically. Keep the terminal open. Press **Ctrl+C** to stop the cluster. Files stay in `data/` between runs.

Use `--data-dir demo-data` for a separate lab. If a port is busy, add `--port 8088 --base-port 9201` and open the address printed in the terminal. [Troubleshooting](docs/LAB.md#troubleshooting)

## Try an outage

Choose **Try a sample file** in an empty cluster. Select **station-readings.csv** to see where the three chunks of the 631,413-byte sample live. Close the map and download a copy for comparison.

| Action, in order | What happens to the sample |
| --- | --- |
| Stop Node 01 | **At risk**. Nodes 02 and 03 can still supply all three chunks. Download the file and check **Activity**. |
| Choose **Verify & repair** | **Protected**. Each remaining node now holds all three chunks. |
| Stop Node 02 | Node 03 can serve the whole file by itself because the repair completed. New uploads require two nodes. |
| Stop Node 03 | The catalog still lists the file. Downloads are disabled and the API returns HTTP 503. |
| Start all three nodes and repair again | The six copies spread back across three nodes. Download the file and [compare its checksum](docs/LAB.md#check-a-recovered-sample). |

**Try the same experiment without repairing.** If you stop Nodes 01 and 02 before the repair, both copies of chunk 1 go offline. The coordinator refuses to return a partial file.

<details>
<summary>See the original placement of the sample's three chunks</summary>

![Chunk 1 on nodes 1 and 2, chunk 2 on nodes 2 and 3, and chunk 3 on nodes 1 and 3.](docs/images/chunks.png)

</details>

## Architecture

```mermaid
flowchart TD
    B["Browser dashboard"] <-->|HTTP on port 8000| C["Python coordinator"]
    C <-->|Metadata| DB[("SQLite catalog")]
    C <-->|Chunks and health| H["Cluster client"]
    H <-->|HTTP| N1["Node 01 · 9101"]
    H <-->|HTTP| N2["Node 02 · 9102"]
    H <-->|HTTP| N3["Node 03 · 9103"]
    N1 --> D1[("node-1")]
    N2 --> D2[("node-2")]
    N3 --> D3[("node-3")]
```

- [run.py](run.py) serves the [dashboard](web/) and API. [cluster.py](cluster.py) starts three independent processes and checks their inventories in parallel.
- [storage.py](storage.py) rotates placement, records a file only after both copies of every chunk are written, and tries a second copy if the first fails verification.
- [node.py](node.py) writes chunks to disk. SQLite holds file names, checksums, chunk order, replica locations and a cleanup queue. The file contents live on the nodes.

[Follow a download step by step](docs/LAB.md#how-a-download-works) · [Run the nodes separately](docs/LAB.md#optional-lab-with-separately-managed-nodes)

## Run the tests

From the project root, use `py -3 -m unittest discover -s tests -v` on Windows or run the following on Linux and macOS.

```sh
python3 -m unittest discover -s tests -v
```

The [12 integration tests](tests/test_cluster.py) start real HTTP services in temporary directories. They cover chunk boundaries, outages, corrupt copies, repair, rebalancing, failed writes, restart recovery and deferred deletion. The test suite leaves your stored files alone.

## Limits and privacy

This is a single-user lab. The coordinator and catalog are single points of failure, and the default nodes share one physical disk. Keep separate backups. The coordinator buffers files in memory, limits uploads to **64 MiB** per file and runs repairs on demand.

Keep the dashboard on loopback. It has no user accounts, and stored chunks are unencrypted. Use sample data. The catalog can retain filenames in recent activity even after deletion. [Git exclusions](.gitignore) cover the standard data folders, chunk files, local catalogs and common credential files.

The dashboard uses DM Sans under the [SIL Open Font License](web/OFL.txt).
