from raven.tools.base import Context, Registry
from raven.tools.computer import computer_tools
from raven.tools.files import file_tools
from raven.tools.planner import planner_tools
from raven.tools.programs import program_tools
from raven.tools.web import web_tools


def build_registry(context: Context) -> Registry:
    return Registry([*computer_tools(context), *planner_tools(context), *file_tools(context), *web_tools(context),
                     *(program_tools(context) if context.programs else [])])
