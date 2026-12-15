"""NeuraControl cloud reporting (PLAN.md section 16). The grading code never calls into this package; counts arrive through the
CashewLog writer thread (`CashewLog.listeners`), everything else is only read. Nothing here writes to the PLC, shared_state or settings."""
