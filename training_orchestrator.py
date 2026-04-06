import subprocess
import time
import os

def run_git_op(msg):
    try:
        subprocess.run(["git", "add", "."], check=True)
        subprocess.run(["git", "commit", "-m", msg], check=True)
        subprocess.run(["git", "push", "Cognos", "master"], check=True)
        print(f"[Git] Successfully pushed: {msg}")
    except Exception as e:
        print(f"[Git Error] {e}")

def main():
    start_time = time.time()
    duration = 3600 # 1 hour
    commit_interval = 180 # 3 minutes
    last_commit = start_time
    
    print(f"Starting long-term training session for 60 minutes...")
    
    session_count = 1
    while (time.time() - start_time) < duration:
        print(f"\n--- Training Session {session_count} ---")
        
        # Run C++ Trainer
        # Each run does 100 epochs by default now (I updated trainer.cpp)
        try:
            result = subprocess.run([r".\CognosTrainer.exe"], capture_output=True, text=True, cwd="build")
            print(result.stdout)
        except Exception as e:
            print(f"Trainer Error: {e}")
            break
            
        # Check if 3 minutes passed for commit
        current_time = time.time()
        if (current_time - last_commit) >= commit_interval:
            print("[System] 3-minute interval reached. Committing progress...")
            run_git_op(f"Training Milestone: Session {session_count}, time elapsed: {int((current_time - start_time)/60)}m")
            last_commit = current_time
            
        session_count += 1
        # Optional: slight sleep to prevent CPU overheating if needed, but here we want speed
        
    print(f"Long-term training complete. Total sessions: {session_count}")

if __name__ == "__main__":
    main()
