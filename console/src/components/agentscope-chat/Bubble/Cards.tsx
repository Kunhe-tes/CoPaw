import React, { useContext, useMemo } from "react";
import {
  useChatAnywhere,
  useCustomCardsContext,
} from "@/components/agentscope-chat";

interface ICardProps {
  code: string;
  component?: React.FC;
  data?: string | any;
  index?: number;
  id?: string;
}

const Card = React.memo(function (props: ICardProps) {
  const cardConfig = useCustomCardsContext();
  const onInput = useChatAnywhere((v) => v.onInput);

  const Component = useMemo(() => {
    if (props.component) return props.component;
    const cardConfigMap = cardConfig;

    return cardConfigMap?.[props.code] || (() => `${props.code} not found`);
  }, [cardConfig, props.code, props.component]);

  if (typeof Component === "function") {
    const { component, ...rest } = props;
    return <Component {...rest} context={{ onInput }} />;
  } else {
    return Component;
  }
});

export default function Cards(props: {
  cards: ICardProps[];
  id: string;
  className?: string;
}) {
  const { cards } = props;
  if (!cards?.length) return null;
  return cards.map((card, index) => {
    const cardComp = (
      <Card
        key={card?.id || index + card.code}
        index={index}
        id={props.id}
        {...card}
      />
    );

    if (card.code === "Text")
      return (
        <div className={props.className} key={index}>
          {cardComp}
        </div>
      );
    return cardComp;
  });
}

export function createCard(code: string, data: any) {
  return {
    code,
    data,
  };
}
