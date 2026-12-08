"""The publish of the model to an analytics store (docs/publish.md).

`design` is the tables, their columns and what each means: the contract a
reader sees, the same for any store. `clickhouse` is the only module that
knows the store is ClickHouse (R-25). The operation itself — what a
building's rows are, who may publish, what is kept — is `plenum.ops.publish`.
"""

from plenum.publish.design import DESIGN_VERSION, TABLES, Column, Table

__all__ = ["DESIGN_VERSION", "TABLES", "Column", "Table"]
