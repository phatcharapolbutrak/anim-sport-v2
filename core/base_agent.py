import logging
from abc import ABC, abstractmethod
from core.models import AgentStatus


class BaseAgent(ABC):
    """
    Base class for all Anim Sport agents.
    Provides logging, status tracking, and error handling.
    """

    def __init__(self, name: str):
        self.name = name
        self.status = AgentStatus.PENDING
        self.logger = logging.getLogger(f"agent.{name}")

    async def run(self, *args, **kwargs):
        """Entry point — wraps execute() with status tracking."""
        self.status = AgentStatus.RUNNING
        self.logger.info(f"[{self.name}] starting...")
        try:
            result = await self.execute(*args, **kwargs)
            self.status = AgentStatus.SUCCESS
            self.logger.info(f"[{self.name}] done ✓")
            return result
        except Exception as e:
            self.status = AgentStatus.FAILED
            self.logger.error(f"[{self.name}] failed: {e}")
            raise

    @abstractmethod
    async def execute(self, *args, **kwargs):
        """Override in each agent subclass."""
        pass
