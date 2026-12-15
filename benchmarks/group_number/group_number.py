"""Visibility for the two-agent Number experiment."""


class ExternalFunction:
    def __init__(self, handlers):
        pass

    def checkVisibility(
        self, state, agent_index, var_name, entities, functions, function_schemas, types
    ):
        schema = functions[var_name].function_schema_name
        if schema == "peeking":
            return True
        if schema == "num":
            return state[f"peeking {agent_index}"] == "t"
        raise ValueError(f"Unexpected Number variable {var_name}")
