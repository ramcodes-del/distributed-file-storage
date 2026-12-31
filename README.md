# Shardbox | Distributed File Storage System

Shardbox lets you upload a file, see exactly where each piece is stored, and download it while a storage process is offline. It is a small Python project for a distributed systems lab. The default setup runs one coordinator and three independent storage servers on your laptop.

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

## Start on Windows

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/) if needed. Select **Add Python to PATH** if the installer offers it.
2. Right-click the ZIP, choose **Extract All**, and open the extracted project folder.
3. Double-click **Start.bat**. Keep the terminal open. If the browser does not open automatically, go to [http://127.0.0.1:8000](http://127.0.0.1:8000).
4. Press **Ctrl+C** in that terminal when finished. Run the same launcher next time. Saved data stays in the project folder.

You can also open the extracted folder in VS Code. Choose **Terminal > New Terminal** and run the following command.

```powershell
py -3 run.py
```

If your Python installation uses the `python` command, run `python run.py`. The Python program serves the dashboard and API together. Opening the HTML file directly or using VS Code Live Server leaves the API unavailable.

## Start on Linux or macOS

From the extracted folder, run the following command in a terminal.

```sh
python3 run.py
```

All server code uses the Python standard library, including SQLite. The web dashboard, icons and fonts are included. No pip packages, npm, XAMPP or cloud account are required. After installing Python, you can run the project offline.

## Demonstrate a storage failure

Use a fresh project folder for the placement example below. Avoid private or irreplaceable files.

1. Check that the cluster map says **3 of 3 online**. Choose **Try a sample file**. The browser generates a CSV of 24,000 simulated weather readings.
2. Select **station-readings.csv** in Files. The chunk map shows three chunks and two assigned copies of each. Download the file once.
3. Close the map and click **Stop** on **Node 01**. That storage process exits. Its files remain on disk. The file changes to **At risk**.
4. Download the file again. In **Activity**, find the download event with a verified SHA-256 checksum. The coordinator read the remaining copies from nodes 2 and 3.
5. With Node 01 still stopped, choose **Verify & repair**. The coordinator writes the two missing active copies to the available nodes. The file returns to **Protected**.
6. Click **Start** on **Node 01**. Choose **Verify & repair** again to restore the original, balanced distribution.

For an optional failure case, start with all three nodes, a balanced sample file and no repair in progress. Stop Node 01 and Node 02 together. Chunk 1 has no active copy. The download should fail with a clear error and no partial file. Start both nodes to recover.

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
| `web/` | HTML, CSS, JavaScript, SVG artwork and DM Sans fonts. Font license included in `web/OFL.txt`. |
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

## Run the automated tests

In the extracted project folder, use this command on Windows.

```powershell
py -3 -m unittest discover -s tests -v
```

On Linux or macOS, use `python3 -m unittest discover -s tests -v`. The tests create their own temporary databases and node directories. They cover single-node outages, data damage, lost copies, failed writes, repair, rebalancing, deletion, duplicate names, empty files and restart recovery.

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
