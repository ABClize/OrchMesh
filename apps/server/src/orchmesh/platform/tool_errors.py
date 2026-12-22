"""Only explicitly safe, actionable tool failures cross the model boundary."""

from typing import TypeVar

from pydantic import BaseModel, ValidationError

Model = TypeVar("Model", bound=BaseModel)


class PlatformToolError(ValueError):
    def __init__(self, code: str, message: str):
        # DBOS replays failed steps by reconstructing exceptions from their args.
        super().__init__(code, message)
        self.code = code
        self.public_message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.public_message}"


def validate_tool_arguments(schema: type[Model], value: object) -> Model:
    try:
        return schema.model_validate(value)
    except ValidationError as error:
        # Only field locations and error types are safe. Input, validator
        # messages and context can contain prompts, paths or credentials.
        raise PlatformToolError(
            "INVALID_TOOL_ARGUMENTS",
            validation_message(schema.model_json_schema(), error),
        ) from None


def validation_message(definition: dict, error: ValidationError) -> str:
    allowed_fields = set(definition.get("properties", {}))
    for nested in definition.get("$defs", {}).values():
        allowed_fields.update(nested.get("properties", {}))
    issues = []
    for issue in error.errors(
        include_input=False, include_context=False, include_url=False
    )[:8]:
        field = (
            ".".join(
                str(part)
                if isinstance(part, int) or part in allowed_fields
                else "<field>"
                for part in issue["loc"]
            )
            or "arguments"
        )
        issues.append(f"{field}: {issue['type']}")
    return "参数不符合工具要求，请检查：" + "; ".join(issues)


def tool_error_message(error: Exception) -> str:
    if isinstance(error, PlatformToolError):
        return str(error)
    return "Platform operation failed; inspect state before retrying"
