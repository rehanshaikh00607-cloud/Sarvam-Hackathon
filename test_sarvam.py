import os
from pathlib import Path
from sarvamai import SarvamAI


def load_dotenv(path: str = ".env") -> None:
    """Load key=value pairs from a .env file into os.environ if not already set."""
    env_file = Path(path)
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value:
            os.environ.setdefault(key, value)


def main() -> None:
    load_dotenv()
    if not os.environ.get("SARVAM_API_KEY"):
        raise SystemExit("SARVAM_API_KEY is missing. Please add it to .env.")

    client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])
    response = client.chat.completions(
        model="sarvam-105b",
        messages=[{"role": "user", "content": "Say hello in one short sentence."}],
    )
    print(response.choices[0].message.content)


if __name__ == "__main__":
    main()
