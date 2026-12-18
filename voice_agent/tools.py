from google.genai import types


def end_call() -> dict:
    """Ends the current call or chat session immediately."""
    return {"status": "success", "action": "terminate_call"}


agent_tools = [
    types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="end_call",
                description=(
                    "Ends the current call or chat session immediately. "
                    "Use this tool after saying goodbye when the user indicates the conversation is over."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={},
                ),
            )
        ]
    )
]
