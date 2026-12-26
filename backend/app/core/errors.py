class DependencyUnavailable(Exception):
    """Safe domain error; never return driver connection details to a client."""

    def __init__(self, dependency: str):
        self.dependency = dependency
        super().__init__(dependency + " unavailable")
