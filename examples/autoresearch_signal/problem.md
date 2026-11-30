# Remove isolated impulse noise

The input is an array of integer time series. Output an array of equally
long filtered series in the same order. Keep both endpoints unchanged.
For every interior sample, use the median of that sample and its original
left and right neighbors. Read neighbors from the input, since updating a
filtered series in place would change results. Leave an empty or short
series unchanged.

For example, [2, 2, 99, 2, 2] should become [2, 2, 2, 2, 2].
Edit only experiment.py and keep its JSON stdin/stdout interface.
