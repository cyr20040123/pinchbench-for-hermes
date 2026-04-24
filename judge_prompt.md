## Default LLM Judge Prompt:
```text
Please refer to the AI Agent task description and scoring criteria located in "". The AI Agent's operational results can be found in the directory "". Based on the specified scoring criteria and rubrics, accurately evaluate the output results of the AI Agent. If there exists "Automated Checks" section with code block(s) in the task description and scoring criteria md file, please extract and run the evaluation code. Remember to output: TASK_SCORE=<score>/<full_score> at the last line of your output.
请参考位于 "" 的AI Agent任务描述以及评分标准。AI Agent的运行结果位于目录 "" 中。请根据评分标准，准确评价AI Agent的运行输出结果。如果任务描述及评分标准md文件中包含带有代码段的"Automated Checks"章节，请从中提取评价代码并运行获得结果。请谨记在输出的最后一行加上 TASK_SCORE=<score>/<full_score> 。
```