#!/usr/bin/env python3
"""
GitHub MCP Server for code management
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequest,
    CallToolResult,
    ListToolsRequest,
    ListToolsResult,
    Tool,
)

# Initialize the server
server = Server("github-mcp")

@server.list_tools()
async def handle_list_tools() -> ListToolsResult:
    """List available tools"""
    return ListToolsResult(
        tools=[
            Tool(
                name="git_status",
                description="Check the current git status",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            Tool(
                name="git_add",
                description="Add files to git staging area",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "files": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of files to add (use '.' for all files)"
                        }
                    },
                    "required": ["files"]
                }
            ),
            Tool(
                name="git_commit",
                description="Commit staged changes",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "description": "Commit message"
                        }
                    },
                    "required": ["message"]
                }
            ),
            Tool(
                name="git_push",
                description="Push commits to remote repository",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "branch": {
                            "type": "string",
                            "description": "Branch to push to (default: current branch)"
                        }
                    },
                    "required": []
                }
            ),
            Tool(
                name="git_pull",
                description="Pull latest changes from remote repository",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "branch": {
                            "type": "string",
                            "description": "Branch to pull from (default: current branch)"
                        }
                    },
                    "required": []
                }
            ),
            Tool(
                name="github_workflow",
                description="Complete workflow: add, commit, and push changes",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "description": "Commit message"
                        },
                        "files": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of files to add (use '.' for all files)"
                        }
                    },
                    "required": ["message"]
                }
            )
        ]
    )

async def run_git_command(args: List[str]) -> Dict[str, Any]:
    """Run a git command and return the result"""
    try:
        result = subprocess.run(
            ["git"] + args,
            capture_output=True,
            text=True,
            cwd=Path.cwd()
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
            "returncode": result.returncode
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "stdout": "",
            "stderr": "",
            "returncode": -1
        }

@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> CallToolResult:
    """Handle tool calls"""
    
    if name == "git_status":
        result = await run_git_command(["status"])
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Git Status:\n{result['stdout']}\n{result['stderr']}"
                }
            ]
        )
    
    elif name == "git_add":
        files = arguments.get("files", [])
        if not files:
            return CallToolResult(
                content=[
                    {
                        "type": "text",
                        "text": "Error: No files specified for git add"
                    }
                ]
            )
        
        result = await run_git_command(["add"] + files)
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Git Add Result:\n{result['stdout']}\n{result['stderr']}"
                }
            ]
        )
    
    elif name == "git_commit":
        message = arguments.get("message", "")
        if not message:
            return CallToolResult(
                content=[
                    {
                        "type": "text",
                        "text": "Error: No commit message provided"
                    }
                ]
            )
        
        result = await run_git_command(["commit", "-m", message])
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Git Commit Result:\n{result['stdout']}\n{result['stderr']}"
                }
            ]
        )
    
    elif name == "git_push":
        branch = arguments.get("branch")
        args = ["push"]
        if branch:
            args.extend(["origin", branch])
        else:
            args.append("origin")
        
        result = await run_git_command(args)
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Git Push Result:\n{result['stdout']}\n{result['stderr']}"
                }
            ]
        )
    
    elif name == "git_pull":
        branch = arguments.get("branch")
        args = ["pull"]
        if branch:
            args.extend(["origin", branch])
        else:
            args.append("origin")
        
        result = await run_git_command(args)
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Git Pull Result:\n{result['stdout']}\n{result['stderr']}"
                }
            ]
        )
    
    elif name == "github_workflow":
        message = arguments.get("message", "")
        files = arguments.get("files", ["."])
        
        if not message:
            return CallToolResult(
                content=[
                    {
                        "type": "text",
                        "text": "Error: No commit message provided"
                    }
                ]
            )
        
        # Step 1: Add files
        add_result = await run_git_command(["add"] + files)
        if not add_result["success"]:
            return CallToolResult(
                content=[
                    {
                        "type": "text",
                        "text": f"Git Add Failed:\n{add_result['stderr']}"
                    }
                ]
            )
        
        # Step 2: Commit
        commit_result = await run_git_command(["commit", "-m", message])
        if not commit_result["success"]:
            return CallToolResult(
                content=[
                    {
                        "type": "text",
                        "text": f"Git Commit Failed:\n{commit_result['stderr']}"
                    }
                ]
            )
        
        # Step 3: Push
        push_result = await run_git_command(["push", "origin"])
        
        workflow_summary = f"""
GitHub Workflow Complete:

1. Git Add: {'✅ Success' if add_result['success'] else '❌ Failed'}
   {add_result['stdout']}

2. Git Commit: {'✅ Success' if commit_result['success'] else '❌ Failed'}
   {commit_result['stdout']}

3. Git Push: {'✅ Success' if push_result['success'] else '❌ Failed'}
   {push_result['stdout']}

Commit Message: {message}
Files Added: {', '.join(files)}
        """
        
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": workflow_summary
                }
            ]
        )
    
    else:
        return CallToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Unknown tool: {name}"
                }
            ]
        )

async def main():
    """Main function"""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="github-mcp",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=None,
                    experimental_capabilities=None,
                ),
            ),
        )

if __name__ == "__main__":
    asyncio.run(main()) 