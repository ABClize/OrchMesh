"""A bounded JSON Schema vocabulary for delegated data. Never rewrite the source."""

import json
from decimal import Decimal
from typing import Annotated, Literal, NotRequired

from pydantic import Field, TypeAdapter, ValidationError
from pydantic_core import PydanticCustomError, SchemaError, SchemaValidator
from pydantic_core import core_schema as cs
from typing_extensions import TypedDict

Key = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
Length = Annotated[int, Field(ge=0, le=10_000_000)]
Scalar = str | int | float | bool


class Object(TypedDict):
    type: Literal["object"]
    properties: dict[Key, "Rule"]
    required: NotRequired[list[Key]]
    additionalProperties: NotRequired[bool]


class Array(TypedDict):
    type: Literal["array"]
    items: "Rule"
    minItems: NotRequired[Length]
    maxItems: NotRequired[Length]
    uniqueBy: NotRequired[Key]


class Value(TypedDict):
    const: NotRequired[Scalar]
    enum: NotRequired[Annotated[list[Scalar], Field(min_length=1, max_length=64)]]


class Text(Value):
    type: Literal["string"]
    minLength: NotRequired[Length]
    maxLength: NotRequired[Length]
    pattern: NotRequired[Annotated[str, Field(max_length=200)]]


class Boolean(Value):
    type: Literal["boolean"]


class Numeric(Value):
    type: Literal["integer", "number"]
    minimum: NotRequired[int | float]
    maximum: NotRequired[int | float]
    exclusiveMinimum: NotRequired[int | float]
    exclusiveMaximum: NotRequired[int | float]
    multipleOf: NotRequired[int | float]


Rule = Annotated[Object | Array | Text | Boolean | Numeric, Field(discriminator="type")]
_RULE = TypeAdapter(Rule)


class InvalidSchema(ValueError):
    """Safe feedback on a proposed rule, before admission."""


class ResultMismatch(ValueError):
    """Only a declared path and a validator code may leave the child."""


def _decimal(value: object) -> Decimal:
    if type(value) not in (int, float):
        raise PydanticCustomError("number_type", "Expected a JSON number")
    return Decimal(str(value))


def _numeric(rule: Numeric) -> cs.CoreSchema:
    integer = rule["type"] == "integer"
    limits = {}
    for key, constraint in (
        ("minimum", "ge"),
        ("maximum", "le"),
        ("exclusiveMinimum", "gt"),
        ("exclusiveMaximum", "lt"),
        ("multipleOf", "multiple_of"),
    ):
        if key in rule:
            value = rule[key]
            if integer and type(value) is not int:
                raise InvalidSchema("integer 的范围和步长必须是整数。")
            limits[constraint] = value if integer else _decimal(value)
    if limits.get("multiple_of", 1) <= 0:
        raise InvalidSchema("multipleOf 必须大于零。")
    for lo in ("ge", "gt"):
        for hi in ("le", "lt"):
            if lo in limits and hi in limits:
                low, high = limits[lo], limits[hi]
                if integer:
                    low += lo == "gt"
                    high -= hi == "lt"
                if low > high or (
                    not integer and low == high and (lo == "gt" or hi == "lt")
                ):
                    raise InvalidSchema("数值上下限冲突。")
    if integer:
        return cs.int_schema(strict=True, **limits)
    step = limits.pop("multiple_of", None)
    schema = cs.no_info_before_validator_function(
        _decimal, cs.decimal_schema(strict=True, allow_inf_nan=False, **limits)
    )
    if step is None:
        return schema

    # Decimal modulo can round or fail outside the ambient precision.
    numerator, denominator = step.as_integer_ratio()

    def exact_multiple(value: Decimal) -> Decimal:
        a, b = value.as_integer_ratio()
        if (a * denominator) % (b * numerator):
            raise PydanticCustomError("multiple_of", "Not an exact multiple")
        return value

    return cs.no_info_after_validator_function(exact_multiple, schema)


def _scalar(rule: Text | Boolean | Numeric) -> cs.CoreSchema:
    if rule["type"] == "string":
        if rule.get("minLength", 0) > rule.get("maxLength", 10_000_000):
            raise InvalidSchema("字符串长度范围冲突。")
        schema = cs.str_schema(
            strict=True,
            min_length=rule.get("minLength"),
            max_length=rule.get("maxLength"),
            pattern=rule.get("pattern"),
            regex_engine="rust-regex",
        )
    elif rule["type"] == "boolean":
        schema = cs.bool_schema(strict=True)
    else:
        schema = _numeric(rule)
    if "const" in rule and "enum" in rule:
        raise InvalidSchema("请选择 const 或 enum 之一。")
    choices = [rule["const"]] if "const" in rule else rule.get("enum")
    if choices is None:
        return schema
    validator = SchemaValidator(schema)
    literals = [validator.validate_python(value) for value in choices]
    if len(set(literals)) != len(literals):
        raise InvalidSchema("enum 不能有重复选项。")
    return cs.chain_schema([schema, cs.literal_schema(literals)])


def _compile(rule: Rule, depth: int = 1) -> cs.CoreSchema:
    if depth > 8:
        raise InvalidSchema("result_schema 最多嵌套 8 层。")
    if rule["type"] == "object":
        props = rule["properties"]
        if not props or len(props) > 64:
            raise InvalidSchema("每个对象需声明 1 到 64 个 properties。")
        if "required" in rule and sorted(rule["required"]) != sorted(props):
            raise InvalidSchema(
                "仅声明必需字段，required 如提供须包含所有 properties。"
            )
        return cs.typed_dict_schema(
            {
                name: cs.typed_dict_field(_compile(field, depth + 1), required=True)
                for name, field in props.items()
            },
            strict=True,
            extra_behavior="ignore"
            if rule.get("additionalProperties", True)
            else "forbid",
        )
    if rule["type"] == "array":
        item = rule["items"]
        minimum = rule.get("minItems", 1)
        if minimum > rule.get("maxItems", 10_000_000):
            raise InvalidSchema("数组长度范围冲突。")
        schema = cs.list_schema(
            _compile(item, depth + 1),
            strict=True,
            fail_fast=True,
            min_length=minimum,
            max_length=rule.get("maxItems"),
        )
        if "uniqueBy" not in rule:
            return schema
        key = rule["uniqueBy"]
        prop = item["properties"].get(key) if "properties" in item else None
        if prop is None or prop["type"] not in ("string", "integer"):
            raise InvalidSchema("uniqueBy 必须指定行内已声明的字符串或整数字段。")

        def distinct(rows: list[dict]) -> list[dict]:
            if len({row[key] for row in rows}) != len(rows):
                raise PydanticCustomError("duplicate_key", "Duplicate key")
            return rows

        return cs.no_info_after_validator_function(distinct, schema)
    return _scalar(rule)


def compile_schema(schema: object) -> SchemaValidator:
    """Only data crosses the DBOS boundary. Rebuild the validator locally."""
    try:
        encoded = json.dumps(schema, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode()) > 8192 or "\\u0000" in encoded:
            raise InvalidSchema("result_schema 超过 8 KiB 或含非法字符。")
        rule = _RULE.validate_python(schema, strict=True, extra="forbid")
        if rule["type"] not in ("object", "array"):
            raise InvalidSchema("result_schema 顶层必须为 object 或 array。")
        return SchemaValidator(_compile(rule))
    except InvalidSchema:
        raise
    except (TypeError, ValueError, SchemaError, ArithmeticError, RecursionError):
        raise InvalidSchema("请检查 result_schema 类型、关键字和约束值。") from None


def freeze_schema(schema: dict | None) -> dict:
    """Check strict types first, then stabilize rule numbers for PostgreSQL JSONB."""
    compile_schema(schema)

    def number(token: str) -> int | float:
        return int(Decimal(token)) if float(token).is_integer() else float(token)

    frozen = json.loads(json.dumps(schema), parse_float=number)
    if len(json.dumps(frozen, ensure_ascii=False).encode()) > 8192:
        raise InvalidSchema("result_schema 展开后超过 8 KiB。")
    return frozen


def validate_result(schema: object, document: dict | list) -> None:
    """Use validation only as a gate. The document and its bytes stay intact."""
    try:
        compile_schema(schema).validate_python(document)
    except ValidationError as exc:
        error = exc.errors(
            include_input=False, include_context=False, include_url=False
        )[0]
        path = "$"
        for item in error["loc"]:
            if isinstance(item, int):
                path += f"[{item}]"
            elif item.isidentifier() and error["type"] != "extra_forbidden":
                path += "." + item
            else:
                path += ".<field>"
        raise ResultMismatch(
            f"结构化结果不符合委派规则，{path[:180]} ({error['type']})。"
        ) from None
