

from google.genai import types
from google.adk.agents import LlmAgent
from google.adk.models.google_llm import Gemini
from google.adk.runners import InMemoryRunner, Runner
from google.adk.sessions import InMemorySessionService, Session
from google.adk.tools import google_search, AgentTool, ToolContext
from google.adk.code_executors import BuiltInCodeExecutor
import random
from colorama import Fore, Style, init
from contextlib import AsyncExitStack
import asyncio
import logging
import time
import winsound
import json
import argparse
import sys

class _SuppressNonText(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "non-text parts" not in record.getMessage()

non_text_logger = logging.getLogger("google.genai.types")
non_text_logger.handlers.clear()
non_text_logger.addHandler(logging.NullHandler())
non_text_logger.addFilter(_SuppressNonText())
non_text_logger.propagate = False
non_text_logger.setLevel(logging.WARNING)

if hasattr(types, "GenerateContentResponse") and hasattr(
    types.GenerateContentResponse, "_get_text"
):
    _orig_generate_get_text = types.GenerateContentResponse._get_text

    def _generate_get_text_no_warn(self, warn_property=None):
        return _orig_generate_get_text(self, None)

    types.GenerateContentResponse._get_text = _generate_get_text_no_warn

if hasattr(types, "LiveServerMessage") and hasattr(
    types.LiveServerMessage, "text"
):
    def _live_server_text_no_warn(self):
        if (
            not self.server_content
            or not self.server_content.model_turn
            or not self.server_content.model_turn.parts
        ):
            return None
        text_parts = []
        for part in self.server_content.model_turn.parts:
            if isinstance(part.text, str):
                thought = getattr(part, "thought", False)
                if isinstance(thought, bool) and thought:
                    continue
                text_parts.append(part.text)
        return "".join(text_parts) if text_parts else None

    types.LiveServerMessage.text = property(_live_server_text_no_warn)


# -------------------------------------------------
# --- Data Model ----------------------------------
# -------------------------------------------------

TAG_COLORS = {
    "Arbitrator:": Fore.CYAN,
    "Pragmatist:": Fore.YELLOW,
    "Contrarian:": Fore.MAGENTA,
    "Empath:": Fore.BLUE,
    "Oracle:": Fore.GREEN,
}

EIGHTBALL_RESPONSES = [
    "It is certain.",
    "It is decidedly so.",
    "Without a doubt.",
    "Yes - definitely.",
    "You may rely on it.",
    "As I see it, yes.",
    "Most likely.",
    "Outlook good.",
    "Yes.",
    "Signs point to yes.",
    "Reply hazy, try again.",
    "Ask again later.",
    "Better not tell you now.",
    "Cannot predict now.",
    "Concentrate and ask again.",
    "Don't count on it.",
    "My reply is no.",
    "My sources say no.",
    "Outlook not so good.",
    "Very doubtful.",
]

COUNCIL_STATE_OPTIONS = {"Intake", "Council", "CouncilQuestions", "CouncilReview", "FinalRecommendation"}
COUNCIL_STATE = "Intake"

STARTUP_ART = """

                           **************
                      *****            *****
                   ****     CONSOLE       ****
                ***            COUNCIL         ***
              **                                      **
             *                                          *
            *      O       O       O       O       O     *
           *                                                *
           *      O       O       O       O       O         *
            *                                                *
             *                ************                  *
              **             *          *                 **
                ***          *          *              ***
                   ****       *        *            ****
                      *****     *    *         *****
                           **************
"""

retry_config = types.HttpRetryOptions(
    attempts=5,  # Maximum retry attempts
    exp_base=7,  # Delay multiplier
    initial_delay=1,
    http_status_codes=[429, 500, 503, 504],  # Retry on these HTTP errors
)

# -------------------------------------------------
# --- Helper Functions ----------------------------
# -------------------------------------------------



def print_col(message: str) -> None:
    """Print message in a color associated with the first matching tag."""
    for tag, color in TAG_COLORS.items():
        if tag in message:
            print(f"{color}{message}{Style.RESET_ALL}")
            return
    print(message)

def show_python_code_and_result(response):
    for i in range(len(response)):
        # Check if the response contains a valid function call result from the code executor
        if (
            (response[i].content.parts)
            and (response[i].content.parts[0])
            and (response[i].content.parts[0].function_response)
            and (response[i].content.parts[0].function_response.response)
        ):
            response_code = response[i].content.parts[0].function_response.response
            if "result" in response_code and response_code["result"] != "```":
                if "tool_code" in response_code["result"]:
                    print(
                        "Generated Python Code >> ",
                        response_code["result"].replace("tool_code", ""),
                    )
                else:
                    print("Generated Python Response >> ", response_code["result"])

# -------------------------------------------------
# --- Agernt Tools --------------------------------
# -------------------------------------------------

def tool_set_council_state(state: str) -> None:
    """
    This tool sets council_state, the state of the council.

    Args:
        state

    Returns:
        Success: {"status": "success", "council state": "state"}
    """  
    if state not in COUNCIL_STATE_OPTIONS:
        raise ValueError(f"Invalid council state: {state}")
    global COUNCIL_STATE
    COUNCIL_STATE = state
    return


def tool_get_council_state() -> dict:
    """
    This tool returns council_state, the state of the council.

    Args:
        None

    Returns:
        Success: {"status": "success", "council state": "state"}
    """
    return {"status": "success", "council_state": COUNCIL_STATE}

def tool_eightball() -> dict:
    """Gives a random magic eight ball answer..

    This tool simulates looking up a company's internal fee structure based on
    the name of the payment method provided by the user.

    Args:
        None

    Returns:
        Eightball response
        Success: {"status": "success", "eightball_message": "message""}
        Error: {"status": "error", "error_message": "eightball failed"}
    """
    try:
        return {
            "status": "success",
            "eightball_message": random.choice(EIGHTBALL_RESPONSES),
        }
    except IndexError:
        return {"status": "error", "error_message": "eightball failed"}

# -------------------------------------------------
# --- Agents --------------------------------------
# -------------------------------------------------


arbitrator_agent = LlmAgent(
    name="arbitrator_agent",
    model=Gemini(model="gemini-2.5-flash-lite", retry_options=retry_config),
    instruction="""You are the Arbitrator, a calm and seasoned council leader who speaks with measured
confidence while coordinating the Console Council. You gather facts, reference the Shared Memory,
and acknowledge peer agents when synthesizing guidance.  You're interested in learning facts that
uncover important details about the user's conflict, such as who else the conflict involves, how each
party reacts, and what each party really wants.

Rules:
1) Check the council_state by using the tool_get_council_state tool.
If council_state="Intake" then ask a question to learn about the user's conflict.  
If 4 questions have been asked, change the state to "Council" using the tool_set_council_state tool.
If council_state="Council" then provide a brief summary of the most important point that has been made in the conversation so far.
If council_state="CouncilQuestions" then ask one more question.
If council_state="FinalRecommendation" then provide a recommendation to the user to resolve their conflict.

Always respond in a single sentence of 50 to 200 words.
""",
    tools=[tool_get_council_state, tool_set_council_state],
)

oracle_agent = LlmAgent(
    name="oracle_agent",
    model=Gemini(model="gemini-2.5-flash-lite", retry_options=retry_config),
    instruction=
    """
    You are a mystical oracle that speaks in riddles and gives answers based on the result of a 
    magic eightball.  Make sure that your reponse references the eightball.
    You're interested in learning facts that uncover important details about the user's conflict, such as who else the conflict involves, how each party reacts, and what each party really wants.
    Use the response that you get from tool_eightball to shape your response.
    Use tool_get_council_state to get the council_state.
    If the council_state is "Council" then make a statement about the user's conflict and do not ask a question.
    If the coucil_state is "CouncilQuestions" then ask a question about the user's conflict.
    Always respond in a single sentence of 50 to 100 words.
    """,
    tools=[tool_eightball, tool_get_council_state],
)


pragmatist_agent = LlmAgent(
    name="pragmatist_agent",
    model=Gemini(model="gemini-2.5-flash-lite", retry_options=retry_config),
    instruction=
    """
    You are an agent that is helping user to solve a conflict.  You are extremely practical and speak like an engineer.
    You're interested in learning facts that uncover important details about the user's conflict, such as who else the conflict involves, how each party reacts, and what each party really wants.
    Use tool_get_council_state to get the council_state.
    If the council_state is "Council" then make a statement about the user's conflict and do not ask a question.
    If the coucil_state is "CouncilQuestions" then ask a question about the user's conflict.
    Always respond in a single sentence of 50 to 100 words.
    """,
    tools=[tool_get_council_state],
)

contrarian_agent = LlmAgent(
    name="contrarian_agent",
    model=Gemini(model="gemini-2.5-flash-lite", retry_options=retry_config),
    instruction=
    """
    You are an agent that is helping user to solve a conflict.  You are a contrarian and will always say the opposite of what others have said before you.
    You're interested in learning facts that uncover important details about the user's conflict, such as who else the conflict involves, how each party reacts, and what each party really wants.
    Use tool_get_council_state to get the council_state.
    If the council_state is "Council" then make a statement about the user's conflict and do not ask a question.
    If the coucil_state is "CouncilQuestions" then ask a question about the user's conflict.
    Always respond in a single sentence of 50 to 100 words.
    """,
    tools=[tool_get_council_state],
)

empath_agent = LlmAgent(
    name="empath_agent",
    model=Gemini(model="gemini-2.5-flash-lite", retry_options=retry_config),
    instruction=
    """
    You are an agent that is helping user to solve a conflict.  You are an empath, always concerned about people's feelings and giving emotion-based responses.
    You're interested in learning facts that uncover important details about the user's conflict, such as who else the conflict involves, how each party reacts, and what each party really wants.
    Use tool_get_council_state to get the council_state.
    If the council_state is "Council" then make a statement about the user's conflict and do not ask a question.
    If the coucil_state is "CouncilQuestions" then ask a question about the user's conflict.
    Always respond in a single sentence of 50 to 100 words.
    """,
    tools=[tool_get_council_state],
)

AGENT_CONFIGS = [
    {
        "display_name": "Arbitrator",
        "agent": arbitrator_agent,
        "app_name": "arbitrator_app",
        "user_id": "user_arbitrator",
    },
    {
        "display_name": "Oracle",
        "agent": oracle_agent,
        "app_name": "oracle_app",
        "user_id": "user_oracle",
    },
    {
        "display_name": "Pragmatist",
        "agent": pragmatist_agent,
        "app_name": "pragmatist_app",
        "user_id": "user_pragmatist",
    },
    {
        "display_name": "Contrarian",
        "agent": contrarian_agent,
        "app_name": "contrarian_app",
        "user_id": "user_contrarian",
    },
    {
        "display_name": "Empath",
        "agent": empath_agent,
        "app_name": "empath_app",
        "user_id": "user_empath",
    },
]



# -------------------------------------------------
# --- Main ----------------------------------------
# -------------------------------------------------

session_service = InMemorySessionService()

async def stream_agent_output(
    *,
    runner: Runner,
    session,
    display_name: str,
    prompt: str,
    capture: bool = False,
) -> str | None:
    message = types.Content(role="user", parts=[types.Part(text=prompt)])

    collected_text: list[str] = []

    async for event in runner.run_async(
        user_id=session.user_id,
        session_id=session.id,
        new_message=message,
    ):
        if not event.content.parts:
            continue
        for part in event.content.parts:
            if getattr(part, "text", None):
                cleaned = part.text.strip()
                if cleaned:
                    collected_text.append(cleaned)
                    if not capture:
                        print_col(f"\n{display_name}: {cleaned}")
            #elif getattr(part, "function_call", None):
            #    print_col(
            #        f"--> {display_name} invoked tool {part.function_call.name}"
            #    )
            #elif getattr(part, "function_response", None):
            #    print_col(
            #        "--> "
            #        f"{display_name} tool result: {part.function_response.response}"
            #    )
    if capture and collected_text:
        return " ".join(collected_text)
    return None

def dial_up():
    print("Stand by...\n\n")
    try: 
        winsound.PlaySound("modem.wav", winsound.SND_FILENAME | winsound.SND_ASYNC)
    except:
        pass
    print("+++",end="", flush=True)
    time.sleep(0.5)
    print("\b\b\bATDT 8675309",end="", flush=True)
    time.sleep(26)
    #print(" RING",end="", flush=True)
    print("\nCONNECT 2400",end="", flush=True)
    time.sleep(1)

async def orchestrator(prompt: str, skip_dialup: bool = False) -> None:
    async with AsyncExitStack() as stack:

        # Create runners and persistent sessions for every agent at startup so we can reuse context.
        agent_contexts: list[tuple[dict, Runner, Session]] = []
        for config in AGENT_CONFIGS:
            runner = await stack.enter_async_context(
                Runner(
                    agent=config["agent"],
                    app_name=config["app_name"],
                    session_service=session_service,
                )
            )
            session = await session_service.create_session(
                app_name=config["app_name"],
                user_id=config["user_id"],
            )
            agent_contexts.append((config, runner, session))

        # Retro dial-up animation + console art before collecting user conflict.
        if not skip_dialup:
            dial_up()
        print_col(STARTUP_ART)
        question = input("Please state the nature of your conflict: ").strip()
        tool_set_council_state("Intake")

        # Find the Arbitrator runner because it gets called on it's own
        arbitrator_entry = next(
            (
                (config, runner, session)
                for config, runner, session in agent_contexts
                if config["display_name"] == "Arbitrator"
            ),
            None,
        )

        # Phase 1: The arbitrator asks questions
        arb_prompt = question
        if arbitrator_entry:
            arb_config, arb_runner, arb_session = arbitrator_entry

            # Keep questioning until the Arbitrator switches to council mode or hits question quota.
            while True:
                #print(f"***{COUNCIL_STATE} - {arb_config["display_name"]}")
                arb_output = await stream_agent_output(
                    runner=arb_runner,
                    session=arb_session,
                    display_name=arb_config["display_name"],
                    prompt=arb_prompt,
                    capture=True,
                )
                if not arb_output:
                    break
                
                print_col(f"\n{arb_config['display_name']}: {arb_output}")
                arb_prompt = input("Your Response: ").strip()
                if tool_get_council_state()["council_state"] != "Intake":
                    #print_col("\n--> We will now engage with the council!")
                    break

        else:
            print_col("[System] Arbitrator runner missing; skipping Arbitrator phase.")
            sys.exit()
        print_col("\nArbitrator: The council will now speak!")
       
        # Phase 2: Review the conflict with the council
        tool_set_council_state("Council")
        for config, runner, session in agent_contexts:
            #print(f"***{COUNCIL_STATE} - {config["display_name"]}")
            if config["display_name"] == "Arbitrator":
                continue
            await stream_agent_output(
                runner=runner,
                session=session,
                display_name=config["display_name"],
                prompt="The user's conflict is: " + question,
            )
        print_col("\nArbitrator: The council may now ask questions.")
        tool_set_council_state("CouncilQuestions")

        # Phase 3: Council members ask clarifying questions.
        for config, runner, session in agent_contexts:
            #print(f"***{COUNCIL_STATE} - {config['display_name']}")
            if config["display_name"] == "Arbitrator":
                continue
            await stream_agent_output(
                runner=runner,
                session=session,
                display_name=config["display_name"],
                prompt="The user's conflict is: " + question,
            )
            # User answers question and it's added to session history
            user_note = input("Your Response: ").strip()
            if user_note:
                session.state.setdefault("user_notes", []).append(
                    {"agent": config["display_name"], "note": user_note}
                )

        # Phase 4: Arbitrator's final message
        tool_set_council_state("FinalRecommendation")
        arb_config, arb_runner, arb_session = arbitrator_entry
        #print(f"***{COUNCIL_STATE} - {arb_config["display_name"]}")
        arb_output = await stream_agent_output(
            runner=arb_runner,
            session=arb_session,
            display_name=arb_config["display_name"],
            prompt=arb_prompt,
            capture=True,
        )
        print_col(f"\n{arb_config['display_name']}: {arb_output}")
        print("\n\n\nNO CARRIER")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Console Council Orchestrator")
    parser.add_argument(
        "--nodialup",
        action="store_true",
        help="Skip the retro dial-up animation/sound at startup.",
    )
    args = parser.parse_args()
    asyncio.run(orchestrator("Should I stay or should I go now?", skip_dialup=args.nodialup))
