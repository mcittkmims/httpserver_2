#!/usr/bin/env python3
"""
Concurrent HTTP load client

Usage:
  python client.py <url> <num_requests> [duration]

Example:
  python client.py http://localhost:6969/images/random1.png 100
  python client.py http://localhost:6969/images/random1.png 10 10

Sends N GET requests concurrently to the given URL and reports per-request
timings plus aggregate statistics (successes, failures, latency percentiles,
throughput). Optional duration parameter specifies the total time (in seconds) 
over which all requests should be distributed.
"""

import argparse
import concurrent.futures
import statistics
import sys
import time
import urllib.error
import urllib.request
import socket
from datetime import datetime
from typing import Dict, Any, List


def fetch_once(idx: int, url: str, timeout: float) -> Dict[str, Any]:
	"""Perform a single GET request and record timing and status.

	Returns a dict with keys: index, success, status, elapsed, bytes, error.
	"""
	start = time.perf_counter()
	status = None
	size = 0
	error = None
	success = False

	try:
		req = urllib.request.Request(url, method="GET")
		with urllib.request.urlopen(req, timeout=timeout) as resp:
			status = getattr(resp, "status", None) or resp.getcode()
			# Read the response to completion to include server processing time
			data = resp.read()
			size = len(data) if data is not None else 0
			success = 200 <= (status or 0) < 400
	except urllib.error.HTTPError as e:
		status = e.code
		error = f"HTTPError: {e.code} {e.reason}"
		success = False
	except urllib.error.URLError as e:
		error = f"URLError: {e.reason}"
		success = False
	except Exception as e:
		error = f"Error: {e}"
		success = False
	finally:
		elapsed = time.perf_counter() - start

	return {
		"index": idx,
		"success": success,
		"status": status,
		"elapsed": elapsed,
		"bytes": size,
		"error": error,
	}


def run_load(url: str, requests: int, concurrency: int, timeout: float, quiet: bool, delay: float = 0.0) -> Dict[str, Any]:
	results: List[Dict[str, Any]] = []
	total_start = time.perf_counter()
	start_time = datetime.now()

	with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
		futures = []
		for i in range(1, requests + 1):
			futures.append(ex.submit(fetch_once, i, url, timeout))
			if delay > 0 and i < requests:
				time.sleep(delay)
		
		for fut in concurrent.futures.as_completed(futures):
			res = fut.result()
			results.append(res)
			if not quiet:
				if res["success"]:
					print(f"#{res['index']:>4}  {res['status']}  {res['elapsed']*1000:8.2f} ms  {res['bytes']:>7} B")
				else:
					print(f"#{res['index']:>4}  FAIL  {res['elapsed']*1000:8.2f} ms  {res.get('error','')} ")

	total_elapsed = time.perf_counter() - total_start
	end_time = datetime.now()
	return {"results": results, "total_elapsed": total_elapsed, "start_time": start_time, "end_time": end_time}


def summarize(results: List[Dict[str, Any]], total_elapsed: float, start_time: datetime, end_time: datetime) -> None:
	latencies = [r["elapsed"] for r in results]
	successes = sum(1 for r in results if r["success"])
	failures = len(results) - successes
	throughput = successes / total_elapsed if total_elapsed > 0 else float("inf")

	def pct(p: float) -> float:
		if not latencies:
			return 0.0
		# statistics.quantiles uses exclusive method by default; simple approach:
		return sorted(latencies)[max(0, min(len(latencies) - 1, int(p * len(latencies) + 0.5) - 1))]

	print("\nSummary")
	print("-------")
	print(f"Start time:       {start_time.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}")
	print(f"End time:         {end_time.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}")
	print(f"Total requests:   {len(results)}")
	print(f"Successful:       {successes}")
	print(f"Failed:           {failures}")
	print(f"Total time:       {total_elapsed:.3f} s")
	print(f"Throughput:       {throughput:.2f} req/s")
	if latencies:
		print("Latency:")
		print(f"  min:            {min(latencies)*1000:8.2f} ms")
		print(f"  avg:            {statistics.mean(latencies)*1000:8.2f} ms")
		print(f"  median:         {statistics.median(latencies)*1000:8.2f} ms")
		print(f"  p90:            {pct(0.90)*1000:8.2f} ms")
		print(f"  p95:            {pct(0.95)*1000:8.2f} ms")
		print(f"  p99:            {pct(0.99)*1000:8.2f} ms")
		print(f"  max:            {max(latencies)*1000:8.2f} ms")


def parse_args(argv: List[str]) -> argparse.Namespace:
	parser = argparse.ArgumentParser(description="Concurrent HTTP load client")
	parser.add_argument("url", help="Target URL (e.g., http://localhost:6969/images/random1.png)")
	parser.add_argument("requests", type=int, help="Total number of requests to send")
	parser.add_argument("duration", type=float, nargs="?", default=0.0, 
	                    help="Total time in seconds to distribute all requests over (default: 0.0 for immediate)")
	return parser.parse_args(argv)


def main(argv: List[str]) -> int:
	args = parse_args(argv)
	if args.requests <= 0:
		print("requests must be > 0", file=sys.stderr)
		return 2

	# Calculate delay between requests based on duration
	if args.duration > 0 and args.requests > 1:
		delay = args.duration / (args.requests - 1)
	else:
		delay = 0.0

	concurrency = min(32, args.requests)
	timeout = 10.0
	quiet = False

	# Get client IP address
	try:
		# Connect to a public DNS server to determine outbound IP
		s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
		s.connect(("8.8.8.8", 80))
		client_ip = s.getsockname()[0]
		s.close()
	except Exception:
		client_ip = "unknown"

	print(f"Client IP:    {client_ip}")
	print(f"Target:       {args.url}")
	print(f"Requests:     {args.requests}")
	print(f"Concurrency:  {concurrency}")
	print(f"Timeout:      {timeout}s")
	if args.duration > 0:
		print(f"Duration:     {args.duration}s (delay: {delay:.3f}s between requests)")

	run_result = run_load(args.url, args.requests, concurrency, timeout, quiet, delay)
	summarize(run_result["results"], run_result["total_elapsed"], run_result["start_time"], run_result["end_time"])
	return 0


if __name__ == "__main__":
	raise SystemExit(main(sys.argv[1:]))

