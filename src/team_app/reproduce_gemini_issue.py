
import os
import sys
import time
import json
from pathlib import Path

# Add the current directory to sys.path so we can import test_team_app
sys.path.append(str(Path(__file__).parent))

import test_team_app

def main():
    prefix = test_team_app.make_automation_prefix("gemini_real")
    print(f"Using automation prefix: {prefix}")
    
    # We want to use the REAL gemini CLI
    # But we need to make sure it's found.
    # On Windows, it might be gemini.cmd
    
    env = {
        # "WIZARD_TEAM_APP_GEMINI_COMMAND": "gemini", # Removed to use default headless python wrapper
    }
    
    # Use simple mode for faster testing
    try:
        proc = test_team_app.launch_app(automation_prefix=prefix, extra_env=env)
        client = test_team_app.AutomationClient(prefix)
        
        print("App launched. Configuring Gemini launcher...")
        
        # Select Gemini launcher (index 3 in the combo box)
        client.ui_select_combo("launcher", 3)
        client.ui_set_check("danger", True) # Gemini usually needs this if it's going to do anything
        
        # Set team mode to simple
        test_team_app.set_team_mode(client, "simple")
        
        prompt = "Hello! Please respond with 'I am Gemini' wrapped in the protocol tokens if you can hear me."
        print(f"Sending prompt: {prompt}")
        
        client.ui_set_text("prompt", prompt)
        client.ui_click("go")
        
        print("Wait for agents to appear...")
        deadline = time.time() + 30
        while time.time() < deadline:
            snap = client.snapshot()
            if snap["agents"] > 0:
                print(f"Agents appeared: {snap['agents']}")
                break
            time.sleep(1)
        else:
            print("Timed out waiting for agents.")
            return
            
        print("Monitoring agent status...")
        deadline = time.time() + 60
        while time.time() < deadline:
            snap = client.snapshot()
            print(f"Phase: {snap['phase']}, Erasmus status: {snap['agent_status_by_agent'].get('erasmus')}")
            
            # Check for "Gemini unavailable" in chat
            chat = client.get_chat()
            for line in chat:
                if "Gemini unavailable" in line.get("text", ""):
                    print(f"FOUND ERROR: {line.get('text')}")
                    # return
            
            if snap["phase"] == "complete":
                print("Task completed!")
                break
            
            # Also look at terminal output
            term = client.terminal_text("erasmus")
            if term:
                print("--- ERASMUS TERMINAL ---")
                print(term)
                print("-------------------------")
                
            time.sleep(2)
        else:
            print("Timed out waiting for task completion.")

    finally:
        if 'proc' in locals():
            test_team_app.kill_app(proc)
        # test_team_app.clean_auto_files(prefix)

if __name__ == "__main__":
    main()
