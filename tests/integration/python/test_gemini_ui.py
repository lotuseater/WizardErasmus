
import os
import sys
import time
import json
from pathlib import Path

# Add the project root and src/team_app to sys.path
ROOT = Path(__file__).parents[3]
sys.path.append(str(ROOT / "src" / "team_app"))

import test_team_app

def main():
    prefix = test_team_app.make_automation_prefix("gemini_ui_test")
    print(f"Using automation prefix: {prefix}")
    
    try:
        # Launch app from root directory to ensure local paths work
        proc = test_team_app.launch_app(automation_prefix=prefix, cwd=str(ROOT))
        client = test_team_app.AutomationClient(prefix)
        
        print("App launched. Configuring Gemini launcher...")
        
        # Select Gemini launcher (index 4 in the combo box)
        client.ui_select_combo("launcher", 4)
        client.ui_set_check("danger", True)
        
        # Ensure Fenrus follows the default launcher
        client.ui_select_combo("fenrus_launcher", 0)
        
        # Set team mode to simple for faster turnaround
        test_team_app.set_team_mode(client, "simple")
        
        task = "Count the number of letters in the word 'Erasmus' and 'Fenrus' and tell me the total."
        print(f"Sending task: {task}")
        
        client.ui_set_text("prompt", task)
        client.ui_click("go")
        
        print("Monitoring progress...")
        deadline = time.time() + 180 # 3 minutes for a real run
        while time.time() < deadline:
            snap = client.snapshot()
            phase = snap.get("phase", "unknown")
            
            if phase == "complete":
                print("Task completed!")
                chat = client.get_chat()
                print("--- CHAT LOG ---")
                for line in chat:
                    print(f"{line.get('sender')}: {line.get('text')}")
                break
                
            # Check for errors in chat
            chat = client.get_chat()
            for line in chat:
                if "Gemini unavailable" in line.get("text", ""):
                    print(f"ERROR: {line.get('text')}")
                    return
            
            time.sleep(5)
        else:
            print("Timed out.")

    finally:
        if 'proc' in locals():
            test_team_app.kill_app(proc)

if __name__ == "__main__":
    main()
