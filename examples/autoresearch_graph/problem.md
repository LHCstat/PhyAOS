# Weighted directed shortest paths

Read a JSON array of directed graph queries. A query contains n vertices
numbered 0 through n-1, a list edges of [source, target, weight] directed
edges with nonnegative integer weights, and vertex indices source and target.
Return a JSON array of shortest distances in the same order. Return null
for an unreachable target and zero when source equals target.

Use a shortest path algorithm that handles zero weights, repeated edges,
and cycles. Keep the experiment a standalone Python program. Edit only
experiment.py and retain its JSON stdin/stdout interface.
