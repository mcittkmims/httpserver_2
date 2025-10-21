# Lab 2 — Concurrent HTTP Server

This repository contains my implementation of a multithreaded HTTP static file server plus a small concurrent load client used to validate the requirements. Below you will find a concise explanation of the concurrency model used, how to run locally and with Docker, a tour of the source tree, and evidence (screenshots) for the counter and rate‑limiting features as well as the concurrency comparison.

## What I built

- Multithreaded HTTP server using a thread pool (`concurrent.futures.ThreadPoolExecutor`).
- Thread‑safe per‑path request counter surfaced in the directory listing UI.
- Per‑IP sliding‑window rate limiting: 5 requests per 1 second (HTTP 429 on exceed) with a custom HTML error page.
- Small load‑client that issues concurrent GET requests and reports latency percentiles and throughput.

## Repository layout

```
.
├── docker-compose.yaml                 # Orchestrates server and client containers
├── client/
│   ├── client.py                       # Concurrent load generator
│   └── Dockerfile                      # Container to run the client
├── server/
│   ├── server.py                       # Multithreaded HTTP server (thread pool)
│   ├── directory.html                  # Directory listing template (shows req counts)
│   ├── error.html                      # 404/other error page
│   ├── ratelimit.html                  # 429 Too Many Requests page
│   └── Dockerfile                      # Container to run the server
├── content/
│   └── public/                         # Files served by the server
│       ├── images/                      
│       ├── memes/ 
│       ├── homework/
│       ├── downloads/
│       └── image.png                   # Example file in root
└── screenshots/                        # Evidence used in this report
```

## How it works (source highlights)

- `server/server.py`
	- Starts a TCP server (port 6969 by default), accepts connections, and submits each to a fixed‑size thread pool. CLI: `python server.py <serve_dir> [port] [max_workers]`.
	- Thread‑safe counter: a global dict `request_counts` guarded by `request_counts_lock`. Each successful GET to a file or directory increments the corresponding key (relative path). Counts are read back and displayed in `directory.html` as `reqs: N`.
	- Rate limiting: per‑IP sliding window (defaults `RATE_LIMIT_REQUESTS=5`, `RATE_LIMIT_WINDOW=1.0s`). Data lives in `client_requests` protected by `client_requests_lock`. Excess traffic gets an HTTP 429 with `ratelimit.html`.
	- Security: resolves paths and rejects path traversal outside the served root.

- `client/client.py`
	- Issues N requests concurrently (up to 32 threads by default) and prints per‑request results plus a summary with min/avg/median/p90/p95/p99/max and throughput. Optional third arg spreads requests evenly over a total duration.

## Run locally (Python)

Prereqs: Python 3.10+.

1) Start the server, serving the repository’s `content/public` directory:

```
python3 server/server.py content/public 6969 10
```

2) In another terminal, send concurrent requests with the client. Examples:

```
# 9 concurrent requests (automatically) to the /images/ directory
python3 client/client.py http://localhost:6969/images/ 9

# Spread 100 requests evenly across 10s (useful for rate‑limit testing)
python3 client/client.py http://localhost:6969/images/ 100 10
```

Notes:
- For the concurrency comparison requested by the lab, I temporarily inserted a ~1s artificial delay inside the request handler; with the thread‑pool server, the total time roughly matched the delay; with the single‑threaded server, the total time scaled with the number of requests. See screenshots below.
- To demonstrate the race condition, I briefly removed the lock around the counter increment and added a small sleep between the read and the write; this produces undercounting. The committed code uses the lock and is correct.

## Run with Docker and Docker Compose

Build and start the stack (one server container, one client container). The shared `./content` folder is mounted read‑only into both containers; the server listens on `localhost:6969`.

```
docker compose up --build
```

By default the client container runs a small demo (it targets `http://server:6969/images/`). You can run custom client commands against the running server like this:

```
docker compose run --rm client python client.py http://server:6969/images/ 20 3.5
```

Dockerfiles:
- `server/Dockerfile` exposes port 6969 and launches `python server.py /app/content/public`.
- `client/Dockerfile` copies the client and allows overriding the command to pass a different URL and request pattern.

## Evidence and results (screenshots)

### Concurrency: single‑threaded vs multithreaded

- Single‑threaded server with ~1s simulated work: requests complete stair‑stepped over ~9s.
  
	![Single‑threaded: 9 requests](screenshots/requests-to-single-threaded-server.png)

- Thread‑pool server (concurrent): all ~1s requests finish around ~1s wall‑clock.
  
	![Multithreaded: 9 requests](screenshots/requests-to-multi-threaded-server.png)

### Request counter: race condition and fix

- Naive increment without synchronization leads to lost updates under load.
  
	![Incorrect counts due to race](screenshots/incorrect_number_of_request_count_because_of_race_condition.png)

- After guarding the counter with a lock, counts match the number of requests.
  
	![Correct counts with lock](screenshots/correct_numbers_of_requests_count_because_of_lock.png)

- Directory UI shows per‑item `reqs:` values (example):
  
	![Directory listing with counters](screenshots/sending_200_requests_to_see_the_count_1.png)
  
	![Another directory view](screenshots/sending_200_requests_to_see_the_count_2.png)

### Rate limiting (5 req/s per IP)

- Staying under the limit keeps throughput stable:
  
	![Within limit](screenshots/sending_requests_in_rate_limit.png)

- Slightly exceeding the limit dramatically reduces successful throughput and yields HTTP 429s:
  
	![Above limit reduces throughput](screenshots/sending_even_a_little_more_than_the_rate_limit_reduces_the_throughput_very_much.png)

- Custom 429 page served by the server when the limit is exceeded:
  
	![HTTP 429 page](screenshots/429_error_html_response.png)

- Per‑IP isolation: while one client is throttled, another client from a different IP continues to be served (the limiter is by IP). Below, Client A triggers the limiter, and Client B still accesses normally:
  
	![Client A triggers limiter — part 1](screenshots/running_100_requests_in_10_sec_to_trigger_rate_limiter.png)
  
	![Client A triggers limiter — part 2](screenshots/running_100_requests_in_10_sec_to_trigger_rate_limiter_2.png)
  
	![Client B (different IP) unaffected — 1](screenshots/in_another_ip_adress_the_limiter_is_not_enabled_1.png)
  
	![Client B (different IP) unaffected — 2](screenshots/in_another_ip_adress_the_limiter_is_not_enabled_2.png)

## Notes

- Default limits: 5 req/s, 1‑second window. Tune `RATE_LIMIT_REQUESTS` and `RATE_LIMIT_WINDOW` in `server/server.py` if needed.
- The server serves only within the configured root and rejects path traversal attempts.
- All screenshots referenced above are available under `./screenshots/` in this repository.

---
