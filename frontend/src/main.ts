import { createApp, h } from "vue";
import { createPinia } from "pinia";
import { ElConfigProvider } from "element-plus/es/components/config-provider/index.mjs";
import "element-plus/es/components/config-provider/style/css";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import App from "./App.vue";
import "./style.css";
import { registerElementPlusComponents } from "./elementPlus";

const app = createApp({
  render: () => h(ElConfigProvider, { locale: zhCn }, () => h(App)),
});

app.use(createPinia());
registerElementPlusComponents(app);
app.mount("#app");
