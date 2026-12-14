EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2
EXIT_AWS = 3


class ToolError(Exception):
    exit_code = EXIT_PROBLEM


class ProblemFound(ToolError):
    exit_code = EXIT_PROBLEM


class UsageError(ToolError):
    exit_code = EXIT_USAGE


class AwsError(ToolError):
    exit_code = EXIT_AWS

    def __init__(self, operation: str, code: str) -> None:
        super().__init__(f"AWS error {code} during {operation}")
        self.operation = operation
        self.code = code
