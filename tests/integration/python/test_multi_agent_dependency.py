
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
    prefix = test_team_app.make_automation_prefix("dependency_test")
    print(f"Using automation prefix: {prefix}")
    
    try:
        proc = test_team_app.launch_app(automation_prefix=prefix, cwd=str(ROOT))
        client = test_team_app.AutomationClient(prefix)
        
        print("App launched. Configuring Gemini launcher...")
        client.ui_select_combo("launcher", 4)
        client.ui_set_check("danger", True)
        client.ui_select_combo("fenrus_launcher", 0)
        test_team_app.set_team_mode(client, "full")
        
        task = "Create a file 'step1.txt' with 'hello', then create 'step2.txt' with the content of 'step1.txt' plus ' world'."
        print(f"Sending task: {task}")
        client.ui_set_text("prompt", task)
        client.ui_click("go")
        
        print("Monitoring progress...")
        deadline = time.time() + 300 # 5 minutes for a complex multi-agent task
        while time.time() < deadline:
            snap = client.snapshot()
            phase = snap.get("phase", "unknown")
            
            # Check workstreams in snapshot if available
            workstreams = snap.get("workstreams", {})
            if workstreams:
                for ws_id, ws in workstreams.items():
                    status = ws.get("meta", {}).get("status", "unknown")
                    deps = ws.get("meta", {}).get("dependencies", [])
                    print(f"Workstream {ws_id}: agent={ws.get('agent_id')}, status={status}, deps={deps}")
            
            if phase == "complete":
                print("Task completed!")
                break
                
            time.sleep(10)
        else:
            print("Timed out.")

    finally:
        if 'proc' in locals():
            test_team_app.kill_app(proc)

if __name__ == "__main__":
    main()
