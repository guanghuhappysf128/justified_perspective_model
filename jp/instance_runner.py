
import datetime
import importlib
import json
import os
import sys
from pathlib import Path
from optparse import OptionParser
import pytz
import logging
# import forward_pddl_model as pddl_model
# import pddl_model as pddl_model
from pddl_model import Problem
from epistemic_model import EpistemicModel

from pddl_parser import PDDLParser
# from latex_converter import epgoal2latex
# import util
from util import setup_logger_handlers,setup_logger

TIMEZONE = pytz.timezone('Australia/Melbourne')
DATE_FORMAT = '%d-%m-%Y_%H-%M-%S'
LOGGER_NAME = "instance_runner"
LOGGER_LEVEL = logging.INFO
# LOGGER_LEVEL = logging.DEBUG

import importlib.util

def load_module_from_path(path):
    path = os.path.abspath(path)
    module_name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load spec from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def load_problem(domain_path, problem_path, external, handlers):
    """Build a fresh problem for a search or independent plan replay."""
    (
        domain_name, problem_name, entities, types, function_schemas,
        action_schemas, rules, functions, initial_state, goals, nesting_base,
    ) = PDDLParser(handlers).run(str(domain_path), str(problem_path))

    if isinstance(external, (str, os.PathLike)):
        if os.path.isfile(external):
            module = load_module_from_path(external)
        else:
            module = importlib.import_module(str(external).removesuffix(".py").replace(os.sep, "."))
        external = module.ExternalFunction(handlers)
    elif hasattr(external, "logger"):
        external.logger.handlers = handlers

    model = EpistemicModel(handlers, entities, functions, function_schemas, types, external, nesting_base)
    problem = Problem(
        entities, types, function_schemas, action_schemas, rules, functions,
        initial_state, goals, model, external, handlers=handlers,
    )
    problem.domain_name = domain_name
    problem.problem_name = problem_name
    problem.domain_path = str(domain_path)
    problem.problem_path = str(problem_path)
    return problem


class Instance:
    problem_path = ""
    domain_path = ""
    instance_name = ""
    external_function = None
    search = None
    
    def __init__(self,instance_name="",problem_path="",domain_path="",external_function= "",search_module= None,search_name = "", debug=False):
        self.problem_path = ""
        self.domain_path = ""
        self.instance_name = ""
        self.external_function = None
        self.search_module = search_module
        
        self.instance_name = instance_name
        self.problem_path = problem_path
        self.domain_path = domain_path
        self.external_function = external_function
        self.search_name = search_name

    def _run(self, output_path, time_out, memory_out, log_debug, plan=None,
             save_belief=None, schemas=None, max_depth=None):
        start_time = datetime.datetime.now().astimezone(TIMEZONE)
        if not output_path:
            output_path = f"output/{start_time.strftime(DATE_FORMAT)}"
        os.makedirs(output_path, exist_ok=True)
        basename = self.instance_name if plan is None else f"{self.instance_name}_validation"
        log_level = logging.DEBUG if log_debug else logging.INFO
        handlers = setup_logger_handlers(
            f"{output_path}/{basename}.log", c_logger_level=log_level, c_display=False
        )
        logger = setup_logger(LOGGER_NAME, handlers, logger_level=LOGGER_LEVEL)
        logger.info("Parsing %s and %s", self.domain_path, self.problem_path)
        problem = load_problem(self.domain_path, self.problem_path, self.external_function, handlers)
        search_class = getattr(self.search_module, self.search_name)
        algorithm = search_class(handlers, self.search_name)
        search_start = datetime.datetime.now().astimezone(TIMEZONE)
        if plan is not None:
            result = algorithm.validating(plan, problem, time_out, memory_out, save_belief, schemas)
        else:
            options = {"max_depth": max_depth} if max_depth is not None else {}
            result = algorithm.searching(problem, time_out, memory_out, **options)
        result.update(
            domain_name=problem.domain_name, problem_name=problem.problem_name,
            search=self.search_name,
            init_time=(search_start - start_time).total_seconds(),
            search_time=(datetime.datetime.now().astimezone(TIMEZONE) - search_start).total_seconds(),
        )
        print(result)
        result_path = f"{output_path}/{basename}.json"
        with open(result_path, "w") as output:
            json.dump(result, output)
        return result, result_path

    def validate(self, output_path, time_out, memory_out, time_debug=False, log_debug=False,
                 plan_actions="", save_belief: str = None, schemas=None):
        if isinstance(plan_actions, str):
            plan = [action.strip() for action in plan_actions.split(",")] if plan_actions.strip() else []
        else:
            plan = list(plan_actions)
        result, _ = self._run(output_path, time_out, memory_out, log_debug, plan, save_belief, schemas)
        return result

    def solve(self, output_path, time_out, memory_out, time_debug=False, log_debug=False, max_depth=None):
        _, path = self._run(output_path, time_out, memory_out, log_debug, max_depth=max_depth)
        return path


def loadParameter():

    """
    Processes the command line input for running the tournament
    """
    usageStr = """
    USAGE:      python runner.py <options>

    """
    parser = OptionParser(usageStr)

    parser.add_option('-d', '--domain', dest="domain_path", help='path to the domain file', default='')
    parser.add_option('-p', '--problem', dest="problem_path", help='path to the problem file', default='')
    parser.add_option('-e', '--external', dest="external_path", help='path to the external function file', default='')
    parser.add_option('-o', '--output', dest="output_path", help='output directory for the running results (default: output/timestamp)',default='')
    parser.add_option('-s', '--search_path', dest="search_path", help='the name of the search algorithm', default='bfs')
    parser.add_option('--log_debug', dest="log_debug", action='store_true', help='enable logging level to debug', default=False)
    parser.add_option('-b', '--belief_mode', dest="belief_mode", type='int', help='should between 0-3', default=1)
    parser.add_option('--time_debug', dest="time_debug", action='store_true', help='enable cProfile', default=False)
    parser.add_option('-t', '--time_out', dest="time_out", help='time_out, default 300s', type='int', default=300)
    parser.add_option('-m', '--memory_out', dest="memory_out", help='memoryout, default 8GB', type='int', default=8)
    parser.add_option("--plan_actions", dest="plan_actions", default=None,
                      help="Validate a comma-separated plan. Use --plan_actions= for the empty plan.")
    parser.add_option("--max-depth", "--max_depth", dest="max_depth", type="int", default=None,
                      help="Maximum plan length during search")

    options, otherjunk = parser.parse_args(sys.argv[1:])
    if otherjunk:
        parser.error(f"Unrecognized options {otherjunk}")
    if options.max_depth is not None and options.max_depth < 0:
        parser.error("--max-depth must be nonnegative")
    return options


def main():
    options = loadParameter()
    search_path = Path(options.search_path)
    search_name = search_path.stem
    if search_path.is_file():
        search_module = load_module_from_path(search_path)
    elif (Path(__file__).parent / "search_algorithms" / f"{search_name}.py").is_file():
        search_module = importlib.import_module(f"search_algorithms.{search_name}")
    else:
        module_name = options.search_path.removesuffix(".py").replace(os.sep, ".")
        search_name = module_name.rsplit(".", 1)[-1]
        search_module = importlib.import_module(module_name)

    domain_name = Path(options.domain_path).resolve().parent.name
    problem_name = Path(options.problem_path).stem
    instance_name = f"{search_name}_{domain_name}_{problem_name}"
    stamp = datetime.datetime.now().astimezone(TIMEZONE).strftime(DATE_FORMAT)
    output_path = options.output_path or f"output/{stamp}"
    instance = Instance(
        instance_name=instance_name, problem_path=options.problem_path,
        domain_path=options.domain_path, external_function=options.external_path,
        search_module=search_module, search_name=search_name,
    )
    if options.time_debug:
        import cProfile
        import io
        import pstats

        profile = cProfile.Profile()
        profile.enable()

    exit_code = 0
    if options.plan_actions is not None:
        result = instance.validate(output_path, options.time_out, options.memory_out,
                                   log_debug=options.log_debug, plan_actions=options.plan_actions)
        if not result["valid"]:
            exit_code = 1
    else:
        instance.solve(output_path, options.time_out, options.memory_out,
                       log_debug=options.log_debug, max_depth=options.max_depth)

    if options.time_debug:
        profile.disable()
        buffer = io.StringIO()
        pstats.Stats(profile, stream=buffer).print_stats()
        rows = "ncalls" + buffer.getvalue().split("ncalls")[-1]
        rows = "\n".join(",".join(line.rstrip().split(None, 5)) for line in rows.splitlines())
        with open(f"{output_path}/{instance_name}_cprofile.csv", "w") as output:
            output.write(rows)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
