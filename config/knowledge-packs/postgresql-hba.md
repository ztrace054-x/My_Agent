# PostgreSQL host authentication

The matching pg_hba.conf rule is chosen in file order. A failed login does not cause PostgreSQL to try a later rule. For configuration review, compare connection type, address, database and role with the effective rule order. Example settings do not show how an actual deployment is configured.
