# Testing warning behavior

Use catch_warnings with record enabled to collect warnings within a controlled test. Set an explicit filter so prior warning history cannot silently suppress the expected event. Check category, count and message. Restore the prior state before other tests run.
