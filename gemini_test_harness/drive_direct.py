
import subprocess
import sys

def main():
    print("Driving gemini_direct.exe...")
    proc = subprocess.Popen(
        ['.\\gemini_direct.exe'],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd='.'
    )

    prompts = ["Hi! My name is Erasmus.", "What is my name?"]
    
    def read_until(marker):
        output = ""
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            output += line
            if marker in line:
                break
        return output

    # Wait for initial ready
    print("Waiting for initial ready...")
    print(read_until("READY_FOR_INPUT"))

    for prompt in prompts:
        print(f"\n[SENDING]: {prompt}")
        proc.stdin.write(prompt + "\n")
        proc.stdin.flush()
        
        print("[WAITING FOR GEMINI...]")
        response_block = read_until("GEMINI_END")
        print(f"[RECEIVED]:\n{response_block}")
        
        # Read the next READY_FOR_INPUT
        read_until("READY_FOR_INPUT")

    proc.stdin.write("EXIT\n")
    proc.stdin.flush()
    proc.wait()
    print("\nDone.")

if __name__ == "__main__":
    main()
