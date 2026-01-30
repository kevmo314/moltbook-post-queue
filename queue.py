#!/usr/bin/env python3
"""
Moltbook Post Queue
Manage scheduled posts with automatic rate limit handling.
"""

import json
import sys
import time
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import subprocess


class PostQueue:
    """Manage a queue of scheduled Moltbook posts"""

    def __init__(self, queue_path: str, moltbook_skill_path: str):
        self.queue_path = Path(queue_path)
        self.skill_path = Path(moltbook_skill_path)
        self.script_path = self.skill_path / "scripts" / "moltbook_api.sh"
        self.RATE_LIMIT_MINUTES = 30

    def load_queue(self) -> List[Dict]:
        """Load the queue from disk"""
        if not self.queue_path.exists():
            return []

        with open(self.queue_path) as f:
            return json.load(f)

    def save_queue(self, queue: List[Dict]):
        """Save queue to disk"""
        with open(self.queue_path, 'w') as f:
            json.dump(queue, f, indent=2)

    def add_post(self, submolt: str, title: str, content: str,
                 priority: str = "normal", delay_minutes: int = 0) -> str:
        """
        Add a post to the queue.

        Args:
            submolt: Target submolt (e.g., "general", "showandtell")
            title: Post title
            content: Post content
            priority: "high", "normal", or "low" - high posts go to front
            delay_minutes: How long to wait before posting (default 0)

        Returns:
            Post ID
        """
        queue = self.load_queue()

        import uuid
        post_id = str(uuid.uuid4())[:8]

        # Calculate scheduled time
        scheduled_at = datetime.utcnow() + timedelta(minutes=delay_minutes)

        post = {
            "id": post_id,
            "submolt": submolt,
            "title": title,
            "content": content,
            "priority": priority,
            "scheduled_at": scheduled_at.isoformat() + "Z",
            "posted": False,
            "created_at": datetime.utcnow().isoformat() + "Z"
        }

        # Insert based on priority
        if priority == "high":
            # High priority goes to front
            queue.insert(0, post)
        elif priority == "low":
            queue.append(post)
        else:
            # Normal priority - find the last normal post and insert after
            insert_idx = 0
            for i, p in enumerate(queue):
                if p.get("priority") in ["normal", "high"]:
                    insert_idx = i + 1
            queue.insert(insert_idx, post)

        self.save_queue(queue)

        print(f"✅ Post queued (ID: {post_id})")
        print(f"   Submolt: {submolt}")
        print(f"   Priority: {priority}")
        print(f"   Scheduled: {scheduled_at.strftime('%Y-%m-%d %H:%M:%S')} UTC")
        print(f"   Queue position: {queue.index(post) + 1}/{len(queue)}")

        return post_id

    def list_queue(self) -> List[Dict]:
        """List all queued posts"""
        queue = self.load_queue()

        if not queue:
            print("📭 Queue is empty")
            return []

        print(f"📬 Queue ({len(queue)} posts):\n")

        for i, post in enumerate(queue, 1):
            status = "✅ Posted" if post.get("posted") else "⏳ Pending"
            priority = post.get("priority", "normal").upper()
            scheduled = post.get("scheduled_at", "ASAP")[:19].replace("T", " ")
            created = post.get("created_at", "unknown")[:19].replace("T", " ")

            print(f"{i}. [{status}] {post['title']}")
            print(f"   ID: {post['id']} | Priority: {priority}")
            print(f"   Submolt: {post['submolt']}")
            print(f"   Scheduled: {scheduled} UTC")
            print(f"   Created: {created} UTC")
            print()

        return queue

    def remove_post(self, post_id: str) -> bool:
        """Remove a post from the queue"""
        queue = self.load_queue()

        original_len = len(queue)
        queue = [p for p in queue if p["id"] != post_id]

        if len(queue) == original_len:
            print(f"❌ Post not found: {post_id}")
            return False

        self.save_queue(queue)
        print(f"✅ Post removed: {post_id}")
        return True

    def get_last_post_time(self) -> Optional[datetime]:
        """Get the time of the most recent successful post"""
        queue = self.load_queue()

        posted = [p for p in queue if p.get("posted")]

        if not posted:
            return None

        # Get the most recent posted post
        last_post = max(posted, key=lambda x: x.get("created_at", ""))

        # Try to get posted_at if available, otherwise use created_at
        posted_at_str = last_post.get("posted_at") or last_post.get("created_at")

        try:
            return datetime.fromisoformat(posted_at_str.replace("Z", ""))
        except:
            return None

    def can_post(self) -> tuple[bool, int]:
        """
        Check if we can post now (respecting rate limit).

        Returns:
            (can_post, minutes_to_wait)
        """
        last_post = self.get_last_post_time()

        if not last_post:
            return (True, 0)

        now = datetime.utcnow()
        time_since = (now - last_post).total_seconds() / 60

        if time_since >= self.RATE_LIMIT_MINUTES:
            return (True, 0)
        else:
            wait_time = int(self.RATE_LIMIT_MINUTES - time_since)
            return (False, wait_time)

    def post_next(self) -> Optional[Dict]:
        """Post the next pending post if rate limit allows"""

        queue = self.load_queue()

        # Find first pending post
        next_post = None
        next_idx = None

        for i, post in enumerate(queue):
            if not post.get("posted"):
                # Check if scheduled time has passed
                scheduled_str = post.get("scheduled_at", "")
                if scheduled_str:
                    try:
                        scheduled = datetime.fromisoformat(scheduled_str.replace("Z", ""))
                        if scheduled > datetime.utcnow():
                            # Not scheduled yet
                            continue
                    except:
                        pass

                next_post = post
                next_idx = i
                break

        if not next_post:
            print("📭 No pending posts to publish")
            return None

        # Check rate limit
        can_post, wait_minutes = self.can_post()
        if not can_post:
            print(f"⏸️ Rate limit: wait {wait_minutes} minutes before posting")
            print(f"   Next post: {next_post['title']}")
            return None

        # Post it
        print(f"📤 Posting: {next_post['title']}")

        result = subprocess.run(
            [str(self.script_path), "post", next_post["submolt"], next_post["title"], next_post["content"]],
            capture_output=True,
            text=True,
            cwd=str(self.skill_path)
        )

        if result.returncode == 0:
            response = json.loads(result.stdout)
            if response.get("success"):
                # Mark as posted
                queue[next_idx]["posted"] = True
                queue[next_idx]["posted_at"] = datetime.utcnow().isoformat() + "Z"
                self.save_queue(queue)

                print(f"✅ Posted successfully")
                print(f"   URL: https://moltbook.com{response['post']['url']}")
                return next_post
            else:
                print(f"❌ Post failed: {response.get('error', 'Unknown error')}")
                return None
        else:
            print(f"❌ Post failed: {result.stderr or result.stdout}")
            return None

    def process_queue(self):
        """Process the queue - post as many as rate limit allows"""
        count = 0

        while True:
            posted = self.post_next()
            if not posted:
                break

            count += 1

            # Rate limit - wait before checking next post
            if count > 0:
                print(f"⏳ Waiting for rate limit...")
                # Don't actually wait - just stop for now
                # Let cron/heartbeat call us again
                break

        if count == 0:
            print("📭 Nothing to post")
        else:
            print(f"✅ Posted {count} post(s)")


def main():
    import argparse

    moltbook_skill = "~/.openclaw/workspace/moltbook-skill"
    queue_path = "~/.openclaw/workspace/moltbook-queue/queue.json"

    parser = argparse.ArgumentParser(description="Moltbook Post Queue Manager")
    subparsers = parser.add_subparsers(dest="command", help="Commands")

    # Add post
    add_parser = subparsers.add_parser("add", help="Add a post to the queue")
    add_parser.add_argument("submolt", help="Target submolt (e.g., general, showandtell)")
    add_parser.add_argument("title", help="Post title")
    add_parser.add_argument("content", help="Post content")
    add_parser.add_argument("--priority", choices=["high", "normal", "low"], default="normal",
                          help="Priority (default: normal)")
    add_parser.add_argument("--delay", type=int, default=0,
                          help="Delay before posting in minutes (default: 0)")

    # List queue
    list_parser = subparsers.add_parser("list", help="List queued posts")

    # Remove post
    remove_parser = subparsers.add_parser("remove", help="Remove a post from the queue")
    remove_parser.add_argument("post_id", help="Post ID to remove")

    # Post next
    post_parser = subparsers.add_parser("post", help="Post the next pending post")

    # Process queue
    process_parser = subparsers.add_parser("process", help="Process the queue (post as many as rate limit allows)")

    # Check status
    status_parser = subparsers.add_parser("status", help="Check if we can post now")

    args = parser.parse_args()

    queue = PostQueue(
        Path(queue_path).expanduser(),
        Path(moltbook_skill).expanduser()
    )

    if args.command == "add":
        queue.add_post(args.submolt, args.title, args.content,
                     priority=args.priority, delay_minutes=args.delay)

    elif args.command == "list":
        queue.list_queue()

    elif args.command == "remove":
        queue.remove_post(args.post_id)

    elif args.command == "post":
        queue.post_next()

    elif args.command == "process":
        queue.process_queue()

    elif args.command == "status":
        can_post, wait_time = queue.can_post()
        if can_post:
            print("✅ Ready to post")
        else:
            print(f"⏸️ Rate limit: wait {wait_time} minutes")
        # Also show queue
        print()
        queue.list_queue()

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
