// NAS AI Space modification: closure-based synchronous Embind adapter. LGPL-2.1-or-later.
function craftInvokerFunction(humanName,argTypes,classType,cppInvokerFunc,cppTargetFunc,isAsync){
  if(argTypes.length<2)throwBindingError('Invalid argument type list');
  const method=argTypes[1]!==null&&classType!==null,stack=usesDestructorStack(argTypes);
  return createNamedFunction(humanName,function(...args){
    if(args.length!==argTypes.length-2)throwBindingError('Invalid argument count for '+humanName);
    const destructors=[],wired=[cppTargetFunc],cleanup=[];
    const convert=(type,value)=>{const result=type.toWireType(stack?destructors:null,value);if(!stack&&type.destructorFunction)cleanup.push([type.destructorFunction,result]);return result;};
    const done=()=>{if(stack)runDestructors(destructors);else for(const [destroy,value] of cleanup)destroy(value);};
    try{
      if(method)wired.push(convert(argTypes[1],this));
      for(let i=0;i<args.length;i++)wired.push(convert(argTypes[i+2],args[i]));
      const raw=cppInvokerFunc(...wired);
      return argTypes[0].name==='void'?undefined:argTypes[0].fromWireType(raw);
    }finally{done();}
  });
}
var __emval_get_method_caller=(argCount,argTypes,kind)=>{const types=emval_lookupTypes(argCount,argTypes),ret=types.shift();return emval_addMethodCaller(function(obj,func,destructorsRef,pointer){const args=[];for(const type of types){args.push(type.readValueFromPointer(pointer));pointer+=type.argPackAdvance;}const value=kind===1?Reflect.construct(func,args):func.apply(obj,args);return ret.isVoid?undefined:emval_returnValue(ret,destructorsRef,value);});};
