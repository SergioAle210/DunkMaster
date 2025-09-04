# English comments
class Memory:
    """Local rolling transcript used by the CLI for context and telemetry."""
    def __init__(self):
        self.messages = []

    def add_user(self, text: str):
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, text: str):
        self.messages.append({"role": "assistant", "content": text})

    def window(self, k: int = 20):
        """Return the last k turns. Adjust to balance context vs. token cost."""
        return self.messages[-k:]
