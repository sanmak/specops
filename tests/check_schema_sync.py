"""Validate that schema.json is well-formed and follows SpecOps conventions.

Checks:
- Valid JSON Schema structure
- All objects use "additionalProperties": false
- All strings have maxLength
- All arrays have maxItems
- Required top-level properties exist

The convention checks also run on spec-schema.json, index-schema.json and
initiative-schema.json, including objects and strings nested in array items.
"""

import json
import sys


def check_constraints(obj, path=""):
    """Recursively check schema constraints."""
    errors = []

    if "properties" in obj:
        for key, value in obj["properties"].items():
            full_path = f"{path}.{key}" if path else key

            # Skip $schema key
            if key == "$schema":
                continue

            prop_type = value.get("type")

            # Strings must have maxLength
            if prop_type == "string" and "maxLength" not in value and "enum" not in value:
                errors.append(f"  Missing maxLength on string: {full_path}")

            # Arrays must have maxItems
            if prop_type == "array" and "maxItems" not in value:
                errors.append(f"  Missing maxItems on array: {full_path}")

            # Recurse into objects
            if prop_type == "object":
                errors.extend(check_constraints(value, full_path))

            # Recurse into array items
            if prop_type == "array":
                errors.extend(check_items(value, full_path))

    # Objects must have additionalProperties: false
    if obj.get("type") == "object" and "additionalProperties" not in obj:
        errors.append(f"  Missing additionalProperties on object: {path or 'root'}")
    elif obj.get("type") == "object" and obj.get("additionalProperties") is not False:
        errors.append(f"  additionalProperties must be false on: {path or 'root'}")

    # Check patternProperties objects
    if "patternProperties" in obj:
        for pattern, value in obj["patternProperties"].items():
            pp_path = f"{path}[{pattern}]" if path else f"[{pattern}]"
            if value.get("type") == "object":
                errors.extend(check_constraints(value, pp_path))

    return errors


def check_items(array_schema, path):
    """Check the item schema of an array (strings need maxLength, objects recurse)."""
    errors = []
    items = array_schema.get("items")
    if not isinstance(items, dict):
        return errors
    item_path = f"{path}[]"
    item_type = items.get("type")
    if item_type == "string" and "maxLength" not in items and "enum" not in items:
        errors.append(f"  Missing maxLength on string: {item_path}")
    if item_type == "object":
        errors.extend(check_constraints(items, item_path))
    if item_type == "array":
        if "maxItems" not in items:
            errors.append(f"  Missing maxItems on array: {item_path}")
        errors.extend(check_items(items, item_path))
    return errors


ARTIFACT_SCHEMAS = ["spec-schema.json", "index-schema.json", "initiative-schema.json"]


def check_artifact_schema(path):
    """Apply the same conventions to an artifact schema (root may be object or array)."""
    try:
        with open(path) as f:
            schema = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        return [f"  Cannot load {path}: {e}"]
    root_type = schema.get("type")
    if root_type == "object":
        return [f"  {path}: {e.strip()}" for e in check_constraints(schema)]
    if root_type == "array":
        errors = []
        if "maxItems" not in schema:
            errors.append(f"  {path}: Missing maxItems on root array")
        errors.extend(f"  {path}: {e.strip()}" for e in check_items(schema, "root"))
        return errors
    return [f"  {path}: root must be type 'object' or 'array'"]


def main():
    try:
        with open("schema.json") as f:
            schema = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"FAIL: Cannot load schema.json: {e}")
        sys.exit(1)

    errors = []

    # Check it's a valid JSON Schema
    if schema.get("type") != "object":
        errors.append("  schema.json root must be type 'object'")

    if "properties" not in schema:
        errors.append("  schema.json must have 'properties'")

    # Check required top-level properties exist
    required_props = ["specsDir", "vertical", "templates", "team", "implementation"]
    for prop in required_props:
        if prop not in schema.get("properties", {}):
            errors.append(f"  Missing required property: {prop}")

    # Check constraints recursively
    errors.extend(check_constraints(schema))

    # Apply the same conventions to the artifact schemas
    for artifact_schema in ARTIFACT_SCHEMAS:
        errors.extend(check_artifact_schema(artifact_schema))

    if errors:
        print("Schema validation FAILED:")
        for err in errors:
            print(f"  {err}")
        print(f"\n{len(errors)} error(s) found")
        sys.exit(1)
    else:
        print("PASS: schema.json is well-formed and follows conventions")
        for artifact_schema in ARTIFACT_SCHEMAS:
            print(f"PASS: {artifact_schema} follows conventions")


if __name__ == "__main__":
    main()
