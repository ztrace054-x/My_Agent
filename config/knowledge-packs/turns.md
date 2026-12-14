# Bounding agent loops

The Agents SDK runner supports max_turns to bound loop execution. Exceeding the limit raises MaxTurnsExceeded. Treat this as an incomplete task. Preserve verified intermediate results separately and avoid reporting requested actions as completed without confirmation.
