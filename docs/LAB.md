# Shardbox lab guide

[Back to the quick start](../README.md) · [Printable guide](../Shardbox_Guide.pdf)

## How a download works

The coordinator reads the list of chunks in order. If a node is down or its copy is damaged, the coordinator tries the other copy. It sends the file only after the final size and checksum match.

```mermaid
flowchart TD
    A["Look up the file and check the nodes"] --> B{"Any node online?"}
    B -->|No| E["HTTP 503 · no file sent"]
    B -->|Yes| C{"More chunks to read?"}
    C -->|Yes| D["Try the next replica of this chunk"]
    D --> F{"Size and SHA-256 match?"}
    F -->|No| G{"Another replica left?"}
    G -->|Yes| D
    G -->|No| E
    F -->|Yes| H["Append the verified bytes"]
    H --> C
    C -->|No| I{"Whole file matches the catalog?"}
    I -->|Yes| J["Send the verified file"]
    I -->|No| E
```

## Where the data goes

The first sample file in an empty cluster is 631,413 bytes. Here is its initial placement.

| Chunk | Size in bytes | Node 01 | Node 02 | Node 03 |
| --- | ---: | :---: | :---: | :---: |
| 1 | 262,144 | Stored | Stored | - |
| 2 | 262,144 | - | Stored | Stored |
| 3 | 107,125 | Stored | - | Stored |

Each node stores two chunks. The physical payload totals 1,262,826 bytes for this sample, excluding metadata and filesystem overhead. The file list counts original bytes once. Node cards count the actual bytes stored on each online node.

| Component | Responsibility |
| --- | --- |
| `run.py` | Serves the dashboard on port 8000, handles requests and starts the local cluster. |
| `storage.py` | Splits files, places and verifies copies, tracks metadata, rebuilds downloads and repairs replicas. |
| `cluster.py` | Starts and stops child processes. Communicates with them over HTTP, including parallel inventory checks. |
| `node.py` | Stores and retrieves individual chunks on ports 9101, 9102 and 9103. |
| `web/` | HTML, CSS, JavaScript, SVG artwork and DM Sans fonts. Font license included in [web/OFL.txt](../web/OFL.txt). |
| `tests/test_cluster.py` | Runs integration tests against real storage processes in temporary folders. |
| `data/catalog.sqlite3` | Saves file IDs, filenames, order, hashes, replica locations, cleanup jobs and recent activity. |
| `data/node-1/`, `data/node-2/`, `data/node-3/` | Hold binary chunk files. Only the corresponding node accesses its folder. |

The `data` directory appears on first launch. Keep the catalog and all node directories together when moving the project. Stop the program before copying the directory. To demonstrate with empty storage, use a separate folder via `--data-dir demo-data`. Your existing data stays in place.

## How the algorithm works

**Upload.** The coordinator assigns a unique file ID. Each chunk is at most 256 KiB, or 262,144 bytes. A rotating starting position spreads successive chunks across the three nodes. The coordinator takes the first two online nodes in that rotation. Both must acknowledge each write. Each node checks the bytes and replaces the destination atomically. The file becomes visible in SQLite only after all writes succeed.

**Read.** For each chunk in order, the coordinator tries an available replica and compares its size and SHA-256 digest with the catalog. A mismatch or failed read triggers a second attempt using the other replica. It checks the complete file before returning any download bytes. Different files can share a name because their IDs differ. An empty file needs only a catalog record.

**Health.** The dashboard requests a fresh inventory every four seconds while visible. Nodes cache checksums for unchanged files. The file status follows the least available chunk. Protected means two apparently good copies of every chunk. At risk means at least one chunk has just one usable copy. Unavailable means one or more chunks have no usable copy. The dashboard labels zero-byte files Empty.

**Repair.** The button rereads actual bytes and checks their hashes. It uses a good copy to replace a missing or damaged copy and can redistribute chunks across the online pair. With all three available, the original placement is preferred. A repair needs one good source and enough distinct nodes for its targets. It cannot recreate data after both copies are permanently lost.

**Delete.** The coordinator removes the file from its catalog and schedules the corresponding chunks for deletion. A node that is offline processes its pending cleanup when the coordinator next reaches it. Interrupted uploads use the same cleanup queue. The latest 200 activity events may still contain filenames.

## What a failed download looks like

With the original placement above, stop Node 01 and Node 02 **before** repairing. Both copies of chunk 1 are offline. Node 03 still has chunks 2 and 3, so it can answer the health check but cannot serve this file. The file shows **Unavailable**. Restart either missing node and try again.

If you first repair with Nodes 02 and 03 online, Node 03 gains chunk 1. Now the same two-node outage leaves a complete file on Node 03. This difference is why node count alone cannot tell you whether a file is readable.

## Check a recovered sample

Generate the sample in the dashboard and download it after stopping one node. In the download directory, run either command and compare the result with the digest in the chunk map.

```powershell
Get-FileHash .\station-readings.csv -Algorithm SHA256
```

```sh
shasum -a 256 station-readings.csv
```

The unmodified sample has this SHA-256 digest.

```text
fadfa2552fcbebc408d2543db251a773002caeae51a7c0a042439e554c551d39
```

For an independent check, the [sample verification script](https://github.com/ramcodes-del/storage-replication-demo/blob/main/sample.py) generates the same CSV using Python.

## Testing at the upload limit

In a separate run on one computer, three independently started nodes stored a 64 MiB file as 256 chunks and 512 replicas. The downloaded bytes matched the input after stopping Node 01 and again after restarting the coordinator with its existing catalog. This was a manual integration check, separate from the automated suite.

## Optional lab with separately managed nodes

The normal launcher is enough for the class demo. To manage the storage services yourself, stop the normal launcher first. Run the following commands in four separate terminals from the project folder. Use `py -3` in place of `python3` on Windows.

```sh
# Terminal 1
python3 node.py --id 1 --data-dir lab-storage
# Terminal 2
python3 node.py --id 2 --data-dir lab-storage
# Terminal 3
python3 node.py --id 3 --data-dir lab-storage
# Terminal 4
python3 run.py --external --data-dir lab-catalog
```

Enter the same private lab key in each terminal when prompted. Use a fresh random string of at least 16 ASCII letters and digits. The prompt hides input. In this mode, use Ctrl+C in a node's own terminal to stop it and repeat its launch command to rejoin. The dashboard omits process controls in external mode.

For a multi-computer lab, put a copy of the project on each participating machine and run one numbered node per storage machine. All services listen only on local loopback. If your lab already provides SSH access, open one tunnel per storage host on the coordinator computer. Replace the example destinations below with your own authorized lab accounts and hosts. Keep each tunnel running.

```sh
ssh -N -L 127.0.0.1:9101:127.0.0.1:9101 student@storage-one
ssh -N -L 127.0.0.1:9102:127.0.0.1:9102 student@storage-two
ssh -N -L 127.0.0.1:9103:127.0.0.1:9103 student@storage-three
```

Start the coordinator using the Terminal 4 command. Use a fresh catalog for each independent cluster. Do not switch between unrelated node sets using the same catalog. The separate-process mode was exercised on one machine. The physical multi-host setup depends on your lab network.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Python is missing | Install Python, reopen the terminal, then check `py -3 --version` or `python --version`. |
| Address already in use | Close the older project window or run `py -3 run.py --port 8088 --base-port 9201`. Open the address shown in the terminal. |
| The dashboard says Disconnected | Start the coordinator in the extracted project folder. Keep the terminal open and reload the local URL. |
| No node appears in external mode | Check the three node IDs, ports, tunnels and shared lab key. |
| Uploads are paused | Start at least two storage nodes. Each file can be up to 64 MiB. |
| A file is At risk | Bring another node online, then choose Verify & repair. |
| A file is Unavailable | Open its chunk map. Restore an offline node holding a missing chunk or recover your original backup. |

## Scope and limits

This is a single-user teaching prototype. The coordinator and its SQLite catalog are single points of failure. The default nodes share a laptop and disk. If that disk fails, every local replica may be lost. The coordinator handles one storage operation at a time and buffers files in memory. Repair runs on demand. The dashboard has no user accounts and the data on disk is unencrypted. Keep the project local, use disposable test files and retain separate backups.

## Updating from the original version

Press Ctrl+C in the old project terminal. Extract this release to a new folder.
To keep your uploaded files, copy the entire old `data` folder beside the new
`Start.bat` before launching. Keep the old folder as a backup. Start the new
version and refresh the dashboard with Ctrl+F5.

To test a complete outage, upload the sample, then stop each node on the dashboard.
Wait for **0 of 3 online**. The file list remains visible because the coordinator
keeps the catalog. Both Download buttons are disabled, including for empty files.
The server rejects new download requests while every node is offline.
Files downloaded earlier remain on your computer. Start the three nodes to restore access.
