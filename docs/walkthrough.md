# Five-minute evaluator walkthrough

## Before the call

Run `uv sync --locked` and `uv run python -m scripts.configure`. Keep the existing configuration if already present. Start the main API with `uv run uvicorn tomato.main:app --host 127.0.0.1 --port 8000`. In a separate terminal run `uv run python -m scripts.demo`. Both stay on this machine. The demo uses a separate temporary database.

## 0:00–1:00 · Follow a rider

Open [the demo city](http://127.0.0.1:8010/ops/?demo=1). Select an active order. The rider, pickup and remaining destination are plotted from the current API state. The dashed line follows the optimized stop sequence. For a batch, scroll the numbered strip to compare both deliveries and the selected order's additional travel time. Shared coordinates carry multiple stop numbers. Streets are illustrative. Zoom, drag, then fit the fleet. Open Fleet, search a rider and inspect reserved and occupied slots. Pause freezes the view while the city continues running. The activity tab shows committed events.

## 1:00–2:00 · Challenge the API

Run `uv run python -m scripts.rehearse`. The standalone client runs in a different process from a fresh HTTP server. It checks ownership, malformed payment signatures, replays, nearest-rider assignment, simultaneous claims, customer streaming and ETA. Show [the actual client](../scripts/contract.py) and [Swagger](http://127.0.0.1:8000/docs).

## 2:00–3:00 · Explain the race

Open [the sequence diagram](../ARCHITECTURE.md#from-payment-to-delivery). The order has one live reservation. The slot counts against capacity as soon as the offer exists. A claim checks the server clock after acquiring the writer. Exactly one competing request can convert the offer. A late acceptance receives 409 even if the worker has not run yet.

## 3:00–4:00 · Show recovery and grounded support

Run `uv run python -m scripts.walkthrough` for the API and SSE trace. If local Ollama and the model are installed, run `uv run python -m scripts.model_check` to require native calls. The unpaid order must report PAYMENT_PENDING. A second delivery cross-checks the rider, GPS and ETA against the customer's stream. There is no evidence of delay during the trip, so the tool must return NO_SIGNAL. Show the ownership checks surrounding inference and the rejection of model-supplied arguments.

## 4:00–5:00 · Defend the measurements

Open [the volume report](endurance.json). Explain the serial service-layer workload and its exclusions. Contrast this with the real HTTP simulator, including the case with ten single-slot riders. Run `uv run python -m pytest -q -s tests/test_backlog.py` to verify that 200 incompatible jobs cannot monopolize dispatch while a rider waits in a second neighborhood. Show [the database schema](../tomato/schema.sql), [recovery migration](../tomato/001.sql) and [failure tests](../tests/test_dispatch.py). The one-writer design and local capacity policy are deliberate limits.

## Optional operator drill

Issue a local admin token with `uv run python -m tomato.security admin` in a private terminal. Use it at [the protected console](http://127.0.0.1:8000/ops/). The token is held in the page's memory. Sign out before screen sharing credentials. The main API never mounts the demo data route.
