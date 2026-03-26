#!/usr/bin/env python3
"""
Direct tool caller for the Wizard Erasmus MCP server.
Called by the C++ bridge to execute cognitive tools from the VS Code extension.

Usage: python call_tool.py <tool_name>
       JSON args are read from stdin to avoid shell quoting issues.
Output: JSON result on stdout
"""
import json
import os
import sys

# Ensure we can import the MCP server modules
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wizard_mcp_server as mcp


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Usage: call_tool.py <tool_name>"}))
        sys.exit(1)

    tool_name = sys.argv[1]

    # Read JSON args from stdin (avoids shell quoting issues)
    try:
        input_data = sys.stdin.read().strip()
        tool_args = json.loads(input_data) if input_data else {}
    except json.JSONDecodeError:
        tool_args = {}

    # Find the tool handler
    handler = None
    for t in mcp.TOOLS:
        if t["name"] == tool_name:
            handler = t["handler"]
            break

    if not handler:
        print(json.dumps({"error": f"Unknown tool: {tool_name}"}))
        sys.exit(1)

    try:
        result = handler(tool_args)
        print(json.dumps(result, default=str))
    except Exception as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
