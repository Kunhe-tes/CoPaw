import { SparkCopyLine } from "@agentscope-ai/icons";
import { IAgentScopeRuntimeResponse } from "../types";
import AgentScopeRuntimeResponseBuilder from "./Builder";
import { Bubble } from "@/components/agentscope-chat";
import { copy } from "../../../../Util/copy";
import { useChatAnywhereOptions } from "../../Context/ChatAnywhereOptionsContext";
import React from "react";

function Usage(props: { input_tokens: string; output_tokens: string }) {
  if (!props.input_tokens || !props.output_tokens) return null;
  return (
    <Bubble.Footer.Count
      data={[
        ["Input", props.input_tokens],
        ["Output", props.output_tokens],
      ]}
    />
  );
}

export default function Tools(props: { data: IAgentScopeRuntimeResponse }) {
  const actionsOptionsList = useChatAnywhereOptions((v) => v.actions?.list) || [
    {
      icon: <SparkCopyLine />,
      onClick: () => {
        copy(JSON.stringify(props.data));
      },
    },
  ];

  const actions = actionsOptionsList.map((i) => ({
    ...i,
    ...(i.render && { children: React.createElement(i.render, { data: props }) }),
    onClick() {
      i.onClick?.(props);
    },
  }));

  if (!AgentScopeRuntimeResponseBuilder.maybeDone(props.data)) return null;
  return (
    <Bubble.Footer
      left={<Bubble.Footer.Actions data={actions} />}
      right={
        <Usage
          input_tokens={props.data.usage?.input_tokens}
          output_tokens={props.data.usage?.output_tokens}
        />
      }
    />
  );
}
