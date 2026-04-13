
import subprocess
import os
import sys
from pathlib import Path

# Add the project root to sys.path so we can find src/team_app
ROOT = Path(__file__).parents[3]
sys.path.append(str(ROOT / "src" / "team_app"))

def test_headless_model_passthrough():
    # Create a dummy gemini.bat that just echo its arguments
    dummy_bat = ROOT / "dummy_gemini.bat"
    with open(dummy_bat, "w") as f:
        f.write("@echo off\n")
        f.write("echo { \"response\": \"Model received: %*\" }\n")
    
    env = os.environ.copy()
    # Set the dummy gemini as the CLI to use
    env["WIZARD_TEAM_APP_GEMINI_CLI"] = str(dummy_bat)
    # Explicitly clear the model env var to test default/override
    if "WIZARD_TEAM_APP_GEMINI_MODEL" in env:
        del env["WIZARD_TEAM_APP_GEMINI_MODEL"]
    
    headless_script = ROOT / "src" / "team_app" / "gemini_headless.py"
    
    print("Testing default model (should be flash)...")
    proc = subprocess.run(
        [sys.executable, str(headless_script)],
        input="test prompt",
        capture_output=True,
        text=True,
        env=env
    )
    print(f"Output: {proc.stdout.strip()}")
    if "--model flash" in proc.stdout:
        print("SUCCESS: Default model is flash")
    else:
        print("FAILURE: Default model is not flash")

    print("\nTesting explicit --model override...")
    proc = subprocess.run(
        [sys.executable, str(headless_script), "--model", "pro"],
        input="test prompt",
        capture_output=True,
        text=True,
        env=env
    )
    print(f"Output: {proc.stdout.strip()}")
    if "--model pro" in proc.stdout:
        print("SUCCESS: Model override to 'pro' works")
    else:
        print("FAILURE: Model override failed")

    # Cleanup
    if dummy_bat.exists():
        dummy_bat.unlink()

if __name__ == "__main__":
    test_headless_model_passthrough()
