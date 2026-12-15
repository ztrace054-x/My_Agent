# Checking service readiness and maintenance stops

With systemd, startup criteria depend on the configured service type. Check the application readiness response and a harmless local request separately from process status. An explicit service stop normally suppresses automatic restart under Restart=. Confirm the service remains stopped and check other activation sources before maintenance.

Source — systemd project, systemd.service Type and Restart, accessed 2026-12-15. https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html
