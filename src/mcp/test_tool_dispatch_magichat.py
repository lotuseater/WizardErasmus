from tool_dispatch_test_support import *

class TestMagicHatTools:

    def test_check_messages_empty(self):
        result = mcp.tool_check_magichat_messages({})
        assert result["status"] == "ok"
        assert result["count"] == 0

    def test_send_update(self):
        result = mcp.tool_send_magichat_update({"message": "Build passed!"})
        assert result["status"] == "ok"
        assert "msg_id" in result

    def test_send_update_with_instance(self):
        result = mcp.tool_send_magichat_update({
            "message": "Instance done", "instance_id": "inst-123"
        })
        assert result["status"] == "ok"

    def test_mark_messages_read(self):
        # Queue a message, then mark it read
        mid = db.queue_magichat_message("incoming", "Hello from phone", sender="user")
        unread = db.get_unread_messages("incoming")
        assert len(unread) == 1

        result = mcp.tool_mark_messages_read({"message_ids": [mid]})
        assert result["status"] == "ok"

        unread = db.get_unread_messages("incoming")
        assert len(unread) == 0

    def test_roundtrip_incoming_outgoing(self):
        """Send from phone, check, reply, verify outgoing."""
        # Simulate incoming message
        db.queue_magichat_message("incoming", "How is the build?", sender="user")

        # Check messages
        result = mcp.tool_check_magichat_messages({})
        assert result["count"] == 1
        assert result["messages"][0]["content"] == "How is the build?"

        # Reply
        mcp.tool_send_magichat_update({"message": "Build is green!"})

        # Verify outgoing
        outgoing = db.get_unread_messages("outgoing")
        assert len(outgoing) == 1
        assert outgoing[0]["content"] == "Build is green!"


# ═══════════════════════════════════════════════════════════════════════
#  DAB SUBPROCESS ERROR HANDLING
# ═══════════════════════════════════════════════════════════════════════


class TestToolRegistration:

    def test_all_tools_callable(self):
        """Every registered tool has a callable handler."""
        for t in mcp.TOOLS:
            assert callable(t["handler"]), f"{t['name']} handler not callable"

    def test_tool_count_minimum(self):
        """At least 80 tools should be registered (DAB+VSCode+instance+cognitive)."""
        assert len(mcp.TOOLS) >= 80, f"Only {len(mcp.TOOLS)} tools registered"

    def test_no_duplicate_names(self):
        names = [t["name"] for t in mcp.TOOLS]
        assert len(names) == len(set(names)), "Duplicate tool names found"

    def test_all_schemas_valid(self):
        """Every tool schema has 'type': 'object'."""
        for t in mcp.TOOLS:
            schema = t["inputSchema"]
            assert schema["type"] == "object", f"{t['name']} schema missing type:object"

    def test_required_fields_in_properties(self):
        """Required fields should exist in properties."""
        for t in mcp.TOOLS:
            schema = t["inputSchema"]
            required = schema.get("required", [])
            properties = schema.get("properties", {})
            for req in required:
                assert req in properties, \
                    f"{t['name']}: required field '{req}' not in properties"
