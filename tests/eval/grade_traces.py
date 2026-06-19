import os
import sys
import json
import yaml
import datetime
from pathlib import Path
from google import genai
from google.genai import types
from rich.console import Console
from rich.table import Table

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

# Ensure we don't spam telemetry
os.environ["GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"

def load_yaml(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def load_json(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)

class SimpleLLMJudge:
    def __init__(self, api_key, model_name="gemini-3.1-flash-lite"):
        self.client = genai.Client(api_key=api_key)
        self.model_name = model_name

    def grade_case(self, metric_name, prompt_template, case_dict):
        import time
        # Extract variables
        prompt_val = ""
        if "prompt" in case_dict and case_dict["prompt"].get("parts"):
            prompt_val = case_dict["prompt"]["parts"][0].get("text", "")
            
        response_val = ""
        if "responses" in case_dict and case_dict["responses"]:
            resp_part = case_dict["responses"][0].get("response", {})
            if resp_part.get("parts"):
                response_val = resp_part["parts"][0].get("text", "")
                
        agent_data_val = json.dumps(case_dict.get("agent_data", {}), indent=2)

        # Build prompt
        # Standard replacements for placeholders
        formatted_prompt = prompt_template.replace("{prompt}", prompt_val)
        formatted_prompt = formatted_prompt.replace("{response}", response_val)
        formatted_prompt = formatted_prompt.replace("{agent_data}", agent_data_val)

        max_retries = 6
        backoff_sec = 10
        for attempt in range(max_retries):
            try:
                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=formatted_prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0
                    )
                )
                # Parse the response JSON
                res_dict = json.loads(response.text)
                score = float(res_dict.get("score", 1.0))
                explanation = res_dict.get("explanation", "No explanation provided.")
                return score, explanation
            except Exception as e:
                err_str = str(e)
                # Check for rate limit or temp availability issues
                is_rate_limit = "RESOURCE_EXHAUSTED" in err_str or "429" in err_str or "quota" in err_str.lower()
                is_unavailable = "UNAVAILABLE" in err_str or "503" in err_str
                
                if (is_rate_limit or is_unavailable) and attempt < max_retries - 1:
                    sleep_time = backoff_sec * (1.5 ** attempt)
                    # Let's add extra sleep on the first retry to let the minute window clear
                    if attempt == 0:
                        sleep_time = 15
                    print(f"[{case_dict.get('eval_case_id')}] API rate limit/unavailable encountered. Retrying in {sleep_time:.1f}s... (Attempt {attempt+1}/{max_retries})")
                    time.sleep(sleep_time)
                else:
                    print(f"Error grading metric {metric_name} on case {case_dict.get('eval_case_id')}: {e}")
                    return 1.0, f"Error calling judge model: {str(e)}"

def main():
    console = Console()
    console.print("[bold]Initializing local LLM-as-judge grader...[/bold]")

    # Get API key from env
    from dotenv import load_dotenv
    load_dotenv()
    
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        console.print("[bold red]Error: GOOGLE_API_KEY not found in environment or .env file.[/bold red]")
        sys.exit(1)

    # Paths
    config_path = Path("tests/eval/eval_config.yaml")
    traces_path = Path("artifacts/traces/generated_traces.json")
    output_dir = Path("artifacts/grades")
    
    if not config_path.exists():
        console.print(f"[bold red]Config file not found at {config_path}[/bold red]")
        sys.exit(1)
    if not traces_path.exists():
        console.print(f"[bold red]Traces file not found at {traces_path}. Please run generate-traces first.[/bold red]")
        sys.exit(1)

    # Load configuration and traces
    config_data = load_yaml(config_path)
    traces_data = load_json(traces_path)
    
    metrics_to_run = config_data.get("metrics_to_run", [])
    custom_metrics = {m["name"]: m for m in config_data.get("custom_metrics", [])}
    
    cases = traces_data.get("eval_cases", [])
    console.print(f"Loaded {len(cases)} eval cases and {len(metrics_to_run)} metrics.")

    # Initialize judge
    judge = SimpleLLMJudge(api_key=api_key)
    
    graded_cases = []
    metric_scores = {name: [] for name in metrics_to_run}
    
    # Run evaluation
    for case in cases:
        case_id = case.get("eval_case_id")
        console.print(f"Grading case: [cyan]{case_id}[/cyan]...")
        case_grades = {}
        
        for metric_name in metrics_to_run:
            if metric_name not in custom_metrics:
                console.print(f"[yellow]Warning: Metric '{metric_name}' definition not found in custom_metrics, skipping.[/yellow]")
                continue
                
            template = custom_metrics[metric_name]["prompt_template"]
            score, explanation = judge.grade_case(metric_name, template, case)
            
            case_grades[metric_name] = {
                "score": score,
                "explanation": explanation
            }
            metric_scores[metric_name].append(score)
            console.print(f"  - {metric_name}: [green]{score}/5.0[/green]")
            
        case_graded = case.copy()
        case_graded["metrics"] = case_grades
        graded_cases.append(case_graded)

    # Compute summary
    summary_metrics = []
    for metric_name in metrics_to_run:
        scores = metric_scores[metric_name]
        mean_score = sum(scores) / len(scores) if scores else 0.0
        summary_metrics.append({
            "metric_name": metric_name,
            "mean": mean_score
        })

    result_json = {
        "summary_metrics": summary_metrics,
        "eval_cases": graded_cases
    }

    # Save outputs
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = output_dir / f"results_{timestamp}.json"
    
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result_json, f, indent=2)
        
    console.print(f"\n[green]Saved full results to: {json_path.resolve()}[/green]")

    # Print summary table
    table = Table(
        title="Evaluation Summary",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("Metric Name", style="cyan")
    table.add_column("Property", style="yellow")
    table.add_column("Value", style="green", justify="right")
    
    for summary in summary_metrics:
        table.add_row(summary["metric_name"], "mean", f"{summary['mean']:.4f}")
        
    console.print(table)
    
    # Print per-case details
    console.print("\n[bold magenta]Per-Case Grading Explanations:[/bold magenta]")
    for case in graded_cases:
        case_id = case.get("eval_case_id")
        console.print(f"\n[bold cyan]Case: {case_id}[/bold cyan]")
        for metric_name, grade_info in case.get("metrics", {}).items():
            console.print(f"  [bold]{metric_name}[/bold] (Score: {grade_info['score']}/5.0)")
            console.print(f"    Reason: {grade_info['explanation']}")

if __name__ == "__main__":
    main()
