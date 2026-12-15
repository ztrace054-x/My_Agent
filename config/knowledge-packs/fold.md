# Repeated local times

A backward daylight saving transition can repeat a local hour. ZoneInfo uses fold=0 for the offset before the transition and fold=1 for the offset after it. Compare UTC conversions of both occurrences when scheduling jobs across a clock change.
