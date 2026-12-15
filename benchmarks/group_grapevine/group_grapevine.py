"""Visibility for the SoCS two-room group Grapevine experiment."""


class ExternalFunction:
    def __init__(self, handlers):
        pass

    def checkVisibility(
        self, state, agent_index, var_name, entities, functions, function_schemas, types
    ):
        variable = functions[var_name]
        schema = variable.function_schema_name
        if schema == "agent_at":
            return True

        owner = variable.entity_index_list[0]
        room = state[f"shared {owner}"]
        hears = room in (1, 2) and room == state[f"agent_at {agent_index}"]
        if schema == "shared":
            return room == 0 or hears
        if schema == "secret":
            return owner == agent_index or hears
        raise ValueError(f"Unexpected Grapevine variable {var_name}")
