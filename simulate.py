"""Reproducible discrete-event comparison for variant 31."""

import bisect
import csv
import json
import random
from collections import deque
from pathlib import Path
from statistics import mean, pstdev


ROOT = Path(__file__).parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
NODES = CONFIG["nodes"]
REQUESTS = CONFIG["requests_per_scenario"]
FAILURES = CONFIG["failure_nodes"]
DURATION = CONFIG["duration_s"]
INTERVAL = CONFIG["maintenance_interval_s"]
KEYSPACE = 2 ** CONFIG["key_bits"]
TIMEOUT_MS = CONFIG["timeout_ms"]
SEED = CONFIG["seed"]


def physical_paths(rng):
    graph = [set() for _ in range(NODES)]
    for node in range(NODES):
        for other in ((node + 1) % NODES, rng.randrange(NODES), rng.randrange(NODES)):
            if node != other:
                graph[node].add(other)
                graph[other].add(node)
    distances = []
    for source in range(NODES):
        depth = bytearray([255]) * NODES
        depth[source] = 0
        pending = deque([source])
        while pending:
            current = pending.popleft()
            for neighbor in graph[current]:
                if depth[neighbor] == 255:
                    depth[neighbor] = depth[current] + 1
                    pending.append(neighbor)
        distances.append(depth)
    return distances


def owner(ring, key):
    return ring[bisect.bisect_left(ring, key) % len(ring)]


def topology(rng):
    identifiers = sorted(rng.sample(range(KEYSPACE), NODES))
    physical = physical_paths(rng)
    positions = {node: index for index, node in enumerate(identifiers)}
    return identifiers, physical, positions


def network_scenario(rng, scenario, identifiers):
    if scenario == "stable":
        return {}
    if scenario == "churn":
        offline = rng.sample(identifiers, FAILURES)
        return {when: set(offline[when // 120 % 4 * 10:when // 120 % 4 * 10 + 10])
                for when in range(120, DURATION, 120)}
    return {DURATION // 2: set(rng.sample(identifiers, FAILURES)),
            DURATION // 2 + 120: set()}


def reorganize(ring):
    successor = {node: ring[(i + 1) % len(ring)] for i, node in enumerate(ring)}
    fingers = {node: tuple(dict.fromkeys(owner(ring, (node + (1 << bit)) % KEYSPACE)
                                       for bit in reversed(range(20)))) for node in ring}
    predecessor = {node: ring[i - 1] for i, node in enumerate(ring)}
    return successor, predecessor, fingers


def simulation(rng, scenario, identifiers, physical, positions):
    changes = network_scenario(rng, scenario, identifiers)
    times = sorted(rng.uniform(0, DURATION) for _ in range(REQUESTS))
    pairs = [(rng.randrange(NODES), rng.randrange(KEYSPACE)) for _ in times]
    events = iter(sorted(changes))
    next_event = next(events, None)
    offline = set()
    ring = identifiers
    successor, predecessor, fingers = reorganize(ring)
    active_ring = ring
    next_maintenance = INTERVAL
    rows = []
    maintenance = []
    for t, (index, key) in zip(times, pairs, strict=True):
        while next_event is not None and next_event <= t:
            offline = changes[next_event]
            active_ring = [node for node in identifiers if node not in offline]
            next_event = next(events, None)
        while next_maintenance <= t:
            # At equal timestamps, departures happen after the periodic update.
            effective_events = [when for when in changes if when < next_maintenance]
            stale_until = changes[max(effective_events)] if effective_events else set()
            refreshed = [node for node in identifiers if node not in stale_until]
            if refreshed != ring:
                successor, predecessor, fingers = reorganize(refreshed)
                ring = refreshed
            count = len(ring)
            maintenance.append((next_maintenance, count,
                                4 * count + 2 * sum(map(len, fingers.values())), 2 * count))
            next_maintenance += INTERVAL

        source = owner(active_ring, identifiers[index])
        target = owner(active_ring, key)
        for algorithm in ("Chord", "ping-pong"):
            current = source
            hops = 0
            messages = 0
            one_way_ms = 0
            while current in successor:
                distance = (key - predecessor[current]) % KEYSPACE
                arc = (current - predecessor[current]) % KEYSPACE
                if 0 < distance <= arc:
                    break
                next_node = successor[current]
                if algorithm == "Chord":
                    key_distance = (key - current) % KEYSPACE
                    next_node = max((candidate for candidate in fingers[current]
                                     if 0 < (candidate - current) % KEYSPACE < key_distance),
                                    key=lambda candidate: (candidate - current) % KEYSPACE,
                                    default=next_node)
                link_ms = 3 + 2 * physical[positions[current]][positions[next_node]]
                messages += 2 if algorithm == "ping-pong" and next_node not in offline else 1
                one_way_ms += 2 * link_ms if algorithm == "ping-pong" else link_ms
                if next_node in offline or one_way_ms >= TIMEOUT_MS or hops >= len(ring):
                    current = None
                    break
                hops += 1
                current = next_node
            returned = current == target
            if returned and hops and algorithm == "Chord":
                one_way_ms += 3 + 2 * physical[positions[target]][positions[source]]
                messages += 1
            success = returned and one_way_ms < TIMEOUT_MS
            state = (len(fingers.get(source, ())) + 1) if algorithm == "Chord" else 1
            rows.append((scenario, algorithm, t, success, hops,
                         one_way_ms if success else TIMEOUT_MS, messages, state))
    return rows, maintenance


def aggregate(rows):
    if not rows:
        return {}
    successful = [item for item in rows if item[3]]
    data = {"queries": len(rows), "success_rate": len(successful) / len(rows)}
    for index, label in ((4, "hops"), (5, "latency_ms"), (6, "messages"), (7, "state")):
        values = [item[index] for item in successful]
        if values:
            data[label] = {"mean": mean(values), "std": pstdev(values)}
    return data


def write_csv(name, header, rows):
    with (ROOT / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)


def main():
    identifiers, physical, positions = topology(random.Random(SEED))
    all_rows = []
    series = []
    aggregate_rows = []
    maintenance_rows = []
    for scenario in ("stable", "churn", "mass_failure"):
        rows, maintenance = simulation(random.Random(SEED + 1), scenario, identifiers, physical, positions)
        all_rows.extend(rows)
        maintenance_rows.extend((scenario, *item) for item in maintenance)
        for algorithm in ("Chord", "ping-pong"):
            selected = [item for item in rows if item[1] == algorithm]
            summary = aggregate(selected)
            index = 2 if algorithm == "Chord" else 3
            summary["maintenance_messages_per_node_second"] = (
                sum(item[index] for item in maintenance) / sum(item[1] * INTERVAL for item in maintenance))
            aggregate_rows.append(dict(scenario=scenario, algorithm=algorithm, **summary))
            for begin in range(0, DURATION, INTERVAL):
                window = aggregate([item for item in selected if begin <= item[2] < begin + INTERVAL])
                series.append(dict(scenario=scenario, algorithm=algorithm, start_s=begin, **window))
    write_csv("lookups.csv", ("scenario", "algorithm", "time_s", "success", "hops",
                             "latency_ms", "messages", "routing_entries"), all_rows)
    write_csv("maintenance.csv", ("scenario", "time_s", "nodes", "chord_messages", "ping_pong_messages"),
              maintenance_rows)
    (ROOT / "summary.json").write_text(json.dumps(aggregate_rows, indent=2) + "\n")
    (ROOT / "series.json").write_text(json.dumps(series, indent=2) + "\n")


if __name__ == "__main__":
    main()
